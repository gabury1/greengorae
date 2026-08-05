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
- 명령 INSERT 전에 대상을 재조회하지 않는다. 엔티티가 들고 온 node_id·hub_id 를 그대로
  넣고, 낡은 값이면 FK 제약이 걸려 도메인 예외가 된다(구 `issue_manual_control` 의 재조회는
  다른 세션이라 TOCTOU 를 닫지도 못했다 — 조용한 재라우팅이 시끄러운 거절로 바뀌었다).
"""

from __future__ import annotations

from datetime import datetime
from typing import Callable, Optional

from sqlalchemy import literal, true, tuple_, exists, func, insert, or_, select, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from uuid import UUID


from app.common.error import AppException, DeviceErrorCode, StoreErrorCode
from app.core.adapters.outbound.persistence.orm.control import (
    DeviceCommandRow,
)
from app.core.adapters.outbound.persistence.orm.device import AirconRow, HubRow, NodeRow
from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.ports.repositories.store_scope import UNSET, Unset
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

    def find_latest(self, *, hub_mac: str, mqtt_cmd_id: int) -> Optional[DeviceCommand]:
        """(허브 MAC, 브로커 발행번호) → 살아 있는 명령 하나. 없으면 `None`.

        `mqtt_cmd_id` 가 1~65535 순환이라 같은 짝의 옛 행이 남아 있다 — `.one_or_none()` 이
        아니라 **최신순 첫 행**을 준다. 구 `update_device_command_ack` 은 그 유일성을
        `status IN ('PENDING','SENT')` 로 만들었는데, 그건 도메인 규칙(끝난 명령은 못 바꾼다)
        이라 이제 엔티티가 진다(포트 docstring).
        """
        device_commands = DeviceCommandRow.__table__
        hubs = HubRow.__table__
        with self.session_factory() as session:
            row = (
                session.execute(
                    select(device_commands)
                    .where(
                        device_commands.c.hub_id
                        == select(hubs.c.id).where(hubs.c.mac_address == hub_mac).scalar_subquery(),
                        device_commands.c.payload["mqtt_cmd_id"].astext == str(mqtt_cmd_id),
                    )
                    .order_by(device_commands.c.created_at.desc())
                    .limit(1)
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        return self._command(row)

    def find_all(
        self,
        *,
        store_id: str,
        limit: int = 50,
        after: tuple[datetime, str] | Unset = UNSET,
    ) -> list[DeviceCommand]:
        """매장의 명령을 최신순으로. **저장값 그대로** — 만료 표시 판정은 엔티티가 진다.

        구 `list_command_logs` 는 여기서 `case(… expires_at < now() → 'EXPIRED')` 로
        표시 상태를 만들어 View 에 담았다. 그 판정은 `DeviceCommand.effective_status` 것이고,
        경계도 갈려 있었다(엔티티 `<=`, 이 SQL `<`). 이제 SQL 은 행만 뽑는다.
        """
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
                raise AppException(StoreErrorCode.STORE_NOT_FOUND)

            rows = (
                session.execute(
                    # 매장 경계는 조인으로 진다 — `device_commands` 에 `store_id` 가 없다.
                    # 명령은 에어컨 직접 · 노드를 거쳐 에어컨 · 허브 셋 중 하나로 매장에 닿는다.
                    select(device_commands)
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
                    # keyset — 지점보다 **과거**인 행만. 정렬이 둘 다 DESC 라 단일 튜플
                    # 비교로 성립한다(방향이 섞이면 OR 로 풀어야 한다).
                    .where(
                        tuple_(device_commands.c.created_at, device_commands.c.id)
                        < tuple_(literal(after[0]), literal(UUID(after[1])))
                        if after is not UNSET
                        else true()
                    )
                    .order_by(device_commands.c.created_at.desc(), device_commands.c.id.desc())
                    .limit(limit)
                )
                .mappings()
                .all()
            )

        return [self._command(row) for row in rows]

    def create(self, command: DeviceCommand) -> DeviceCommand:
        """명령 한 행을 만든다 — **엔티티가 정한 값을 그대로 넣는다.**

        구 이름은 `issue_manual_control(store_id, command)` 였고 네 가지가 겹쳐 있었다:
          · `manual_control` 은 **인바운드 채널 이름**이다(대시보드 수동 제어). 포트가
            그것을 알면 같은 저장소를 다른 경로가 부르는 순간 이름이 거짓이 된다.
          · `store_id` 를 받는데 `device_commands` 에 그 컬럼이 없다 — 저장에 안 쓰이고
            오직 재조회 인자였다.
          · 엔티티가 들고 온 `node_id`·`hub_id` 를 **버리고** 재조회 값으로 덮었다.
            엔티티를 받으면서 그 필드를 안 믿는 모양이다(`announce` 가 경고하는 그 함정의
            반대편).
          · 그 재조회가 **다른 세션**이라 원자가 아니었다. 구 주석이 그 사실을 적어 뒀다 —
            "재조회는 위의 다른 세션이라 이 트랜잭션과 원자적이지 않다". 창을 좁혔을 뿐
            TOCTOU 를 닫지 못했고, 실제로 잘못된 쓰기를 막는 것은 FK 제약이다.
            비용만 내고 보장은 안 주는 코드라 걷었다.

        대상이 없거나 방금 사라졌으면 FK 위반이 나고 그것을 도메인 예외로 번역한다 —
        호출자(`ManualControlUsecase`)는 그 앞에서 이미 같은 코드로 존재를 확인한다.

        ⚠️ `expires_at` 은 **DB 시계 기준 TTL** 이라 엔티티 값을 안 쓴다(clock 규약 §6).
        `created_at` 도 `server_default now()` 를 받는다. 그 둘이 이 슬롯이 일부러 안 넣는
        컬럼이고, 등록부(`_CANON_CRUD_ADAPTERS` 의 여섯째 칸)가 그 선언을 스키마에 맞댄다.
        """
        device_commands = DeviceCommandRow.__table__
        try:
            with write_tx(self.session_factory) as session:
                inserted = session.execute(
                    insert(device_commands)
                    .values(
                        # `id`·`command_type`·`source`·`status` 는 엔티티가 들고 온다
                        # (`DeviceCommand.issue` — uuid7 발급 + 저장 제약 셋의 사전 검증).
                        id=command.id,
                        aircon_id=command.aircon_id,
                        node_id=command.node_id,
                        hub_id=command.hub_id,
                        member_id=command.member_id,
                        command_type=command.command_type,
                        payload=command.payload,
                        source=command.source,
                        status=command.status,
                        # 갓 발행된 명령엔 없는 값들이지만 **명시한다** — 통짜 생성이라
                        # 빠진 컬럼은 "DB 가 정한다"는 뜻이 되고, 이 셋은 그렇지 않다.
                        sent_at=command.sent_at,
                        acked_at=command.acked_at,
                        error_message=command.error_message,
                        # ⚠️ **DB 시계다.** 만료 표시가 조회 시점에 `expires_at` 으로
                        # 판정되는데 그 비교 상대가 DB 시계라, 발행을 앱 시계로 찍으면
                        # skew 만큼 TTL 이 늘거나 준다. 같은 행의 `created_at` 도
                        # `server_default now()` 라 한 행 안에서 두 시계가 갈린다.
                        # `tests/integration/test_dashboard_command_expiry_db.py` 가
                        # |expires_at - (created_at + TTL)| < 2s 로 그 관계를 잰다.
                        expires_at=func.now()
                        + func.make_interval(0, 0, 0, 0, 0, 0, self.command_ack_ttl_seconds),
                    )
                    .returning(*device_commands.c)
                )
                row = inserted.mappings().first()
                assert row is not None, "방금 넣은 명령 행을 같은 트랜잭션에서 못 읽었다"
        except IntegrityError as exc:
            # 타겟(에어컨/노드/허브)이 방금 사라졌다 — 구 판은 INSERT 앞에 재조회를 두어
            # 이 자리를 좁혔는데, 그 조회가 다른 세션이라 창이 남아 있었다. 이제 DB 가
            # 막고 여기서 번역만 한다.
            raise AppException(DeviceErrorCode.DASHBOARD_AIRCON_NOT_FOUND) from exc

        # 저장된 행으로 재구성한다 — DB 가 정한 값(`expires_at`·`created_at`)이 실려 온다.
        return self._command(row)

    @staticmethod
    def _command(row: RowMapping) -> DeviceCommand:
        """행 → 엔티티. **저장값 그대로, 엄격하게.**

        관용(깨진 `payload` JSONB → 빈 dict 강하)을 여기 두면 안 된다. U 가 통짜 UPDATE 라
        그 빈 값이 되쓰여 **명령 본문이 영구 소실**된다. 파싱 실패는 그대로 올린다.

        `decision_id` 는 `device_commands` 에 **컬럼이 없다** — 엔티티에만 있는 필드라
        복원할 값이 없고, 아래 통짜 UPDATE 의 `.values()` 에도 안 들어간다.
        """
        return DeviceCommand.model_validate(dict(row))

    def update(self, command_id: UUID, mutate: Callable[[DeviceCommand], None]) -> DeviceCommand:
        """비관적 락 5단계. 무엇이 옳은지는 엔티티가 판정한다.

        구 `mark_failed` 는 `WHERE id` 하나로 `.values(status="FAILED", …)` 를 발행해
        **엔티티가 지는 종착 방어를 아예 안 걸었다** — 이미 `ACKED` 인 명령도 `FAILED` 로
        되돌렸고 DB 도 안 막았다(`ck_device_commands_acked_at` 은 `status != 'ACKED'` 면
        무조건 통과라 `acked_at` 이 남은 `FAILED` 행이 조용히 생겼다). 이제 그 판정은
        `DeviceCommand.fail`/`mark_sent`/`mark_acked` 가 진다.
        """
        device_commands = DeviceCommandRow.__table__
        with write_tx(self.session_factory) as session:
            # (1) 대상 행을 잠근다. 매장 경계 arm 은 없다 — `device_commands` 는 매장에
            #     매달린 테이블이 아니고(`store_id` 컬럼이 없다) 경계는 발행 시점에
            #     `issue_manual_control` 이 이미 쳤다.
            locked = (
                session.execute(
                    select(device_commands).where(device_commands.c.id == command_id).with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if locked is None:
                raise AppException(DeviceErrorCode.COMMAND_NOT_FOUND)

            # (2) 잠근 행 → 엔티티 복원. 저장값 그대로.
            entity = self._command(locked)

            # (3) 호출자가 준 콜백. 갈 수 없는 전이면 여기서 예외가 나고 아래 UPDATE 는
            #     발행되지 않는다 — `write_tx` 가 커밋 없이 끝나 롤백된다.
            mutate(entity)

            # (4) 저장 시점 불변식 없음 — 이 엔티티의 규칙은 전부 한 행으로 판정된다.

            # (5) 통짜 UPDATE + RETURNING. `device_commands` 14컬럼 중 식별자를 뺀 13개를
            #     전부 적는다. 여기서 빠진 컬럼은 지워지는 게 아니라 **갱신이 조용히 유실**된다.
            #     시각 셋(`sent_at`·`acked_at`·`created_at`)은 잠근 행에서 복원한 값을 그대로
            #     되쓴다 — 값이 안 바뀌므로 DB 시계/앱 시계 판정이 달라지지 않는다.
            row = (
                session.execute(
                    update(device_commands)
                    .where(device_commands.c.id == command_id)
                    .values(
                        aircon_id=entity.aircon_id,
                        node_id=entity.node_id,
                        hub_id=entity.hub_id,
                        member_id=entity.member_id,
                        command_type=entity.command_type.value,
                        payload=entity.payload,
                        source=entity.source.value,
                        status=entity.status.value,
                        sent_at=entity.sent_at,
                        acked_at=entity.acked_at,
                        expires_at=entity.expires_at,
                        error_message=entity.error_message,
                        created_at=entity.created_at,
                    )
                    .returning(*device_commands.c)
                )
                .mappings()
                .first()
            )
            # (5-1) 오늘은 도달 불가다 — (1)의 락 술어와 (5)의 UPDATE 술어가 같은 `id` 라
            #     잠긴 행은 반드시 갱신된다. 그래도 막는 이유는 두 술어 중 한쪽만 손대는
            #     변경이 실제로 일어나기 때문이다.
            if row is None:
                raise AppException(DeviceErrorCode.COMMAND_NOT_FOUND)
        # (6) 갱신된 행으로 재구성해 반환. 저장값 그대로다.
        return self._command(row)
