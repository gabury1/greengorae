"""PostgresDeviceCommandRepository — DeviceCommandRepository 포트의 Postgres 구현.

device_commands 갱신·조회와 대시보드 수동 제어(레코드 생성→ACK/실패 마킹) 흐름만
진다. 업무 판정은 하지 않는다 — 규칙은 usecase가 이미 적용한 뒤 이 저장소를
부르므로, 여기서는 변환과 왕복만 한다. 수동 제어 대상 조회 투영은 여기 없다 —
postgres_device_command_queries.py 소관이며 그쪽과는 파일 단위로 남남이다
(import-linter 독립성 계약).

- 질의는 SQLAlchemy Core `select()`/`insert()`/`update()` 표현식(ORM 엔티티
  `__table__`)으로 짠다 — 손으로 쓴 질의문 없음.
- Row 매핑은 postgres_telemetry_repository.py와 이 파일이 함께 쓰는 row_converters를 그대로 import한다
  (사본 금지 — 저장소마다 타임존 처리가 갈리는 것을 막기 위함, row_converters.py 상단 경고 참조).
- 명령 INSERT 전에 필요한 대상 조회는 조회 구현과 함께 쓰는 device_command_projections를
  그대로 import한다(접두사 없는 공유 모듈 — 사본 금지).
"""

from __future__ import annotations

from typing import Optional

from sqlalchemy import Integer, Text, case, cast, exists, func, insert, or_, select, update
from sqlalchemy.dialects.postgresql import array
from sqlalchemy.orm import Session, sessionmaker
from uuid6 import uuid7

from app.common.error import AppException, DeviceErrorCode, StoreErrorCode
from app.core.adapters.outbound.persistence.device_command_projections import (
    _fetch_manual_control_target,
)
from app.core.adapters.outbound.persistence.orm.control import (
    DeviceCommandRow,
)
from app.core.adapters.outbound.persistence.orm.device import AirconRow, HubRow, NodeRow
from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.adapters.outbound.persistence.row_converters import _iso_or_none
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.ports.contracts.dashboard import (
    CommandLogView,
    ManualControlRecordsView,
)
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository


class PostgresDeviceCommandRepository(DeviceCommandRepository):
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        command_ack_ttl_seconds: int = 30,
    ):
        self.session_factory = session_factory
        # 수동 제어 명령 ACK 대기 TTL — INSERT 시 expires_at = now() + TTL 기록
        self.command_ack_ttl_seconds = command_ack_ttl_seconds

    def update_device_command_ack(self, hub_id: str, cmd_id: int, success: bool) -> None:
        status = "ACKED" if success else "FAILED"
        error_message = None if success else "MQTT ACK reported failure"
        device_commands = DeviceCommandRow.__table__
        hubs = HubRow.__table__
        # 원 SQL의 `acked_at = case when :status = 'ACKED' then now() else acked_at end`·
        # `error_message = coalesce(:error_message, error_message)`는 :status/:error_message가
        # 호출마다 고정된 파이썬 값(둘 다 위에서 이미 확정)이라, DB CASE/COALESCE 없이
        # 여기서 분기해 SET 절 자체를 구성해도 결과가 같다 — status!='ACKED'면 acked_at을
        # SET에서 아예 빼 원래 값을 보존하고(=CASE의 else 분기), error_message가 None이면
        # 마찬가지로 빼서 기존 값을 보존한다(=COALESCE(NULL, 기존값)).
        values: dict = {"status": status}
        if status == "ACKED":
            values["acked_at"] = func.now()
            # 전송 시각이 비어 있으면 함께 채운다(격자 G-1). 아래 WHERE 가 `PENDING` 도
            # 받으므로, 전송 마킹 전에 ACK 가 먼저 도착하면 `sent_at` 이 NULL 인 채 ACKED 가
            # 되어 `ck_device_commands_sent_at` 위반 → 500 이었다. 확인이 왔다는 것 자체가
            # 나갔다는 증거이므로 그 시각을 전송 시각으로 삼는다.
            # 같은 규칙을 `DeviceCommand.mark_acked` 가 이미 진다 — 배선 전환으로 이 경로가
            # 엔티티를 거치게 되면 여기 분기는 사라진다.
            values["sent_at"] = func.coalesce(device_commands.c.sent_at, func.now())
        if error_message is not None:
            values["error_message"] = error_message
        with write_tx(self.session_factory) as session:
            session.execute(
                update(device_commands)
                .where(
                    device_commands.c.hub_id
                    == select(hubs.c.id).where(hubs.c.mac_address == hub_id).scalar_subquery(),
                    device_commands.c.payload["mqtt_cmd_id"].astext == str(cmd_id),
                    device_commands.c.status.in_(("PENDING", "SENT")),
                )
                .values(**values)
            )

    def list_dashboard_command_logs(
        self,
        store_id: str,
        limit: int = 50,
        cursor: str | None = None,
    ) -> Optional[list[CommandLogView]]:
        stores = StoreRow.__table__
        device_commands = DeviceCommandRow.__table__
        aircons = AirconRow.__table__
        nodes = NodeRow.__table__
        hubs = HubRow.__table__

        direct_aircon = aircons.alias("direct_aircon")
        target_node = nodes.alias("target_node")
        node_aircon = aircons.alias("node_aircon")
        target_hub = hubs.alias("target_hub")

        with self.session_factory() as session:
            store_exists = session.execute(select(exists().where(stores.c.id == store_id))).scalar_one()

            if not store_exists:
                # '매장 없음'을 반환값(None)에 실으면 호출자마다 디코딩 가드가 필요해지고,
                # 소비처가 그 신호를 서로 다르게(에러/무시) 다뤄 계약이 흐려진다. 여기서 확정한다.
                raise AppException(StoreErrorCode.DASHBOARD_STORE_NOT_FOUND)

            # lazy EXPIRED 표시 — DB UPDATE 없음, 늦은 ACK 도착 시 ACKED로 자연 복귀
            status_expr = case(
                (
                    device_commands.c.status.in_(("PENDING", "SENT"))
                    & device_commands.c.expires_at.isnot(None)
                    & (device_commands.c.expires_at < func.now()),
                    "EXPIRED",
                ),
                else_=device_commands.c.status,
            ).label("status")

            rows = (
                session.execute(
                    select(
                        cast(device_commands.c.id, Text).label("id"),
                        device_commands.c.command_type,
                        device_commands.c.source,
                        status_expr,
                        cast(device_commands.c.aircon_id, Text).label("aircon_id"),
                        cast(device_commands.c.node_id, Text).label("node_id"),
                        cast(device_commands.c.hub_id, Text).label("hub_id"),
                        device_commands.c.payload,
                        device_commands.c.sent_at,
                        device_commands.c.acked_at,
                        device_commands.c.error_message.label("failure_reason"),
                        device_commands.c.created_at,
                    )
                    .select_from(
                        device_commands.outerjoin(
                            direct_aircon, direct_aircon.c.id == device_commands.c.aircon_id
                        )
                        .outerjoin(target_node, target_node.c.id == device_commands.c.node_id)
                        .outerjoin(node_aircon, node_aircon.c.id == target_node.c.aircon_id)
                        .outerjoin(target_hub, target_hub.c.id == device_commands.c.hub_id)
                    )
                    .where(
                        or_(
                            direct_aircon.c.store_id == store_id,
                            node_aircon.c.store_id == store_id,
                            target_hub.c.store_id == store_id,
                        )
                    )
                    .order_by(device_commands.c.created_at.desc(), device_commands.c.id.desc())
                    .limit(limit)
                )
                .mappings()
                .all()
            )

        return [
            CommandLogView(
                id=row["id"],
                command_type=row["command_type"],
                source=row["source"],
                status=row["status"],
                aircon_id=row["aircon_id"],
                node_id=row["node_id"],
                hub_id=row["hub_id"],
                payload=row["payload"] or {},
                sent_at=_iso_or_none(row["sent_at"]),
                acked_at=_iso_or_none(row["acked_at"]),
                failure_reason=row["failure_reason"],
                created_at=_iso_or_none(row["created_at"]) or "",
            )
            for row in rows
        ]

    def create_dashboard_manual_control_records(
        self,
        store_id: str,
        command: DeviceCommand,
    ) -> ManualControlRecordsView:
        # 조회 구현(PostgresDeviceCommandQueries)을 부를 수 없어(파일 단위 독립성 계약)
        # 같은 조회 본문을 공유 모듈에서 직접 부른다 — 세션만 여기서 연다.
        with self.session_factory() as session:
            target = _fetch_manual_control_target(session, store_id, str(command.aircon_id))
        if target is None:
            # usecase(ManualControlUsecase.execute)가 같은 조회로 이미 존재를 확인했으므로,
            # 여기서 다시 None이면 그 확인과 이 트랜잭션 사이의 TOCTOU(대상이 방금
            # 오프라인/삭제)다 — usecase가 던지는 것과 동일 코드로 맞춘다.
            raise AppException(DeviceErrorCode.DASHBOARD_AIRCON_NOT_FOUND)

        device_commands = DeviceCommandRow.__table__
        # control_request_id는 저장하지 않고 발급만 한다 — 응답 계약(dashboard_response의
        # control_request_id)을 유지하되, 뒷받침하던 dashboard_ac_control_requests 테이블은
        # 20260727_0002에서 걷었다. 그 테이블을 읽는 엔드포인트가 애초에 0개라 이 id로
        # 조회할 수 있는 것이 처음부터 없었다 — 즉 저장을 멈춰도 관측 가능한 차이가 없다.
        # 필드 자체를 응답에서 빼는 건 FE 동시 수정이 필요한 별건이다.
        control_request_id = uuid7()
        with write_tx(self.session_factory) as session:
            session.execute(
                insert(device_commands).values(
                    # `id`·`command_type`·`source`·`status` 는 엔티티가 들고 온다
                    # (`DeviceCommand.issue` — uuid7 발급 + 저장 제약 셋의 사전 검증).
                    # 전에는 여기서 uuid7 을 만들고 세 어휘를 리터럴로 박았다.
                    id=command.id,
                    aircon_id=command.aircon_id,
                    # ⚠️ 라우팅 두 컬럼은 **엔티티 값이 아니라 위에서 재조회한 대상**이다.
                    # 재조회는 usecase 의 앞선 확인과 이 INSERT 사이의 TOCTOU 를 잡으려고
                    # 있는데(없으면 FK 위반 500), 엔티티가 들고 온 값(usecase 가 그 앞선
                    # 조회에서 세운 것)을 쓰면 그 가드가 무력해진다 — 노드가 방금 지워졌으면
                    # 낡은 id 로 INSERT 해 FK 500 이 난다. 짧아졌을 뿐 창은 남아 있다:
                    # 재조회는 위의 **다른 세션**이라 이 트랜잭션과 원자적이지 않다.
                    node_id=target.ir_node_id,
                    hub_id=target.hub_id,
                    member_id=command.member_id,
                    command_type=command.command_type,
                    payload=command.payload,
                    source=command.source,
                    status=command.status,
                    # make_interval(secs => N)과 동일 — 7-인자 전부를 명시해 named
                    # notation(secs =>)을 위치인자 호출로 재현한다(둘 다 초 단위 interval).
                    #
                    # ⚠️ 이 `now()` 는 **DB 시계**다. **엔티티가 `expires_at` 을 들고 와도
                    # 그 값을 쓰지 않는다** — 그래서 `issue(ttl=…)` 를 주지 않는 것이
                    # 호출부(ManualControlUsecase)의 계약이고, TTL 설정
                    # (`command_ack_ttl_seconds`)의 소유자도 아직 이 어댑터다.
                    # 앱 시계로 옮기지 않는다(clock 규약 §4 의 (a)·(c)):
                    #   (a) 만료 표시가 조회 시점에 `expires_at < now()`(DB 시계)로
                    #       판정된다 — 발행을 앱 시계로 찍으면 skew 만큼 TTL 이 늘거나
                    #       준다.
                    #   (c) 같은 행의 `created_at` 은 `server_default now()`(DB 시계)라,
                    #       expires_at 만 옮기면 한 행 안에서 두 시계가 갈린다.
                    #       `tests/integration/test_dashboard_command_expiry_db.py` 가
                    #       |expires_at - (created_at + TTL)| < 2s 로 그 관계를 재고
                    #       있어, 옮기는 순간 그 테스트가 앱-DB 시계 편차 측정기로 변한다.
                    # 규약 정본: app/common/clock.py
                    expires_at=func.now()
                    + func.make_interval(0, 0, 0, 0, 0, 0, self.command_ack_ttl_seconds),
                )
            )

        return ManualControlRecordsView(
            control_request_id=str(control_request_id),
            command_id=str(command.id),
        )

    def mark_dashboard_device_command_failed(
        self,
        command_id: str,
        error_message: str,
    ) -> None:
        device_commands = DeviceCommandRow.__table__
        with write_tx(self.session_factory) as session:
            session.execute(
                update(device_commands)
                .where(device_commands.c.id == command_id)
                .values(status="FAILED", error_message=error_message)
            )

    def mark_dashboard_device_command_sent(
        self,
        command_id: str,
        mqtt_cmd_id: int,
    ) -> None:
        device_commands = DeviceCommandRow.__table__
        with write_tx(self.session_factory) as session:
            session.execute(
                update(device_commands)
                .where(device_commands.c.id == command_id)
                .values(
                    status="SENT",
                    sent_at=func.now(),
                    # jsonb_set(payload, '{mqtt_cmd_id}', to_jsonb(cast(:mqtt_cmd_id as integer)), true)와
                    # 동일 — ARRAY['mqtt_cmd_id']는 '{mqtt_cmd_id}'::text[] 리터럴과 값이 같다(경로 배열).
                    payload=func.jsonb_set(
                        device_commands.c.payload,
                        array(["mqtt_cmd_id"]),
                        func.to_jsonb(cast(mqtt_cmd_id, Integer)),
                        True,
                    ),
                )
            )
