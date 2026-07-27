"""DeviceRepository 포트의 Postgres 구현 어댑터."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID

from sqlalchemy import delete, func, insert, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.common.error import AppException, DashboardErrorCode, DeviceErrorCode
from app.core.adapters.outbound.persistence.orm.device import (
    AirconRow,
    HubRow,
    NodeRow,
)
from app.core.adapters.outbound.persistence.orm.control import (
    ControlDecisionRow,
    ControlPolicyRow,
    DashboardAcControlRequestRow,
    DeviceCommandRow,
)
from app.core.ports.repositories.device_repository import DeviceRepository
from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.ports.contracts.composite import AirconWithNodesView, HubWithNodesView
from app.core.domain.services.device.offline_status_service import OfflineStatusService


class PostgresDeviceRepository(DeviceRepository):
    """엔진 대신 container 소유의 단일 `sessionmaker`를 주입받는다(auth 저장소와 동형).

    메서드 하나 = `Session` 하나(open → commit/rollback → close) — 구 "메서드=
    트랜잭션"(`engine.begin()`/`engine.connect()`) 경계를 그대로 보존한다. 쓰기
    메서드는 `session.commit()`으로 명시 커밋하고, 읽기 메서드는 커밋 없이
    `with` 종료 시 Session.close()의 암묵적 rollback으로 닫힌다.
    순수 CRUD·단건 SELECT는 SQLAlchemy Core `select()`/`insert()`/`update()`
    표현식(ORM 엔티티 `__table__`)으로 수행한다. upsert는 Postgres dialect
    `pg_insert().on_conflict_do_update()` 표현식으로 수행한다. control FK 그래프
    삭제(delete_aircon)도 orm/control.py에 매핑된 control 테이블 엔티티로 Core
    `delete()`를 조합해 raw SQL 없이 같은 세션(=트랜잭션)에서 원자 삭제하며,
    삭제 순서(자식→부모)는 FK 의존 순서 그대로 보존한다 — raw `text()`는 없다.
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        offline_threshold_seconds: int = OfflineStatusService.NODE_OFFLINE_THRESHOLD_SECONDS,
        hub_offline_threshold_seconds: int = OfflineStatusService.HUB_OFFLINE_THRESHOLD_SECONDS,
    ):
        self.session_factory = session_factory
        # 오프라인 판정 임계 — 운영 튜닝용 주입값(기본값·판정 규칙은 도메인
        # OfflineStatusService 소유). 노드=센서 리포트 주기, 허브=heartbeat 주기.
        self.offline_threshold_seconds = offline_threshold_seconds
        self.hub_offline_threshold_seconds = hub_offline_threshold_seconds

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    def _hub(self, row: RowMapping) -> Hub:
        return Hub(
            id=row["id"],
            store_id=row["store_id"],
            name=row["name"],
            mac_address=row["mac_address"],
            firmware_version=row["firmware_version"],
            ip_address=row["ip_address"],
            status=OfflineStatusService.effective_status(
                row["status"],
                row["last_seen_at"],
                row["created_at"],
                datetime.now(timezone.utc),
                self.hub_offline_threshold_seconds,
            ),
            node_count=row.get("node_count", 0) or 0,  # 목록·단건·미등록·upsert에서 채워진다
            last_seen_at=row["last_seen_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _node(self, row: RowMapping) -> Node:
        return Node(
            id=row["id"],
            aircon_id=row["aircon_id"],
            hub_id=row["hub_id"],
            name=row["name"],
            mac_address=row["mac_address"],
            node_type=row["node_type"],
            firmware_version=row["firmware_version"],
            install_location=row["install_location"],
            install_note=row["install_note"],
            # TG-159: 마이그 전 코드 경로(컬럼 부재)·NULL 방어 → 0.0 폴백
            setpoint_offset=float(row.get("setpoint_offset", 0.0) or 0.0),
            status=OfflineStatusService.effective_status(
                row["status"],
                row["last_seen_at"],
                row["created_at"],
                datetime.now(timezone.utc),
                self.offline_threshold_seconds,
            ),
            last_seen_at=row["last_seen_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    @staticmethod
    def _node_count() -> object:
        # node_count 상관 스칼라 서브쿼리: (SELECT count(*) FROM nodes n WHERE n.hub_id = h.id).
        # nodes만 FROM에 두면 바깥 hubs.c.id 참조가 자동 correlate 되어 허브당 노드 수를
        # 계산한다(구 raw text와 동일 SQL). 허브 목록·단건·미등록 3곳이 공유.
        nodes = NodeRow.__table__
        hubs = HubRow.__table__
        return (
            select(func.count())
            .select_from(nodes)
            .where(nodes.c.hub_id == hubs.c.id)
            .scalar_subquery()
            .label("node_count")
        )

    @staticmethod
    def _aircon(row: RowMapping) -> Aircon:
        return Aircon(
            id=row["id"],
            store_id=row["store_id"],
            name=row["name"],
            brand=row["brand"],
            protocol=row["protocol"],
            model=row["model"],
            rated_kw=row["rated_kw"],
            install_location=row["install_location"],
            status=row["status"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # ------------------------------------------------------------------ #
    # Upsert                                                               #
    # ------------------------------------------------------------------ #

    def upsert_hub(
        self,
        mac_address: str,
        name: str,
        firmware_version: str,
        status: DeviceStatus,
    ) -> Hub:
        # 상태 전이는 도메인이 결정한다(heartbeat 수신 = ONLINE). 저장소는 넘겨받은
        # status를 INSERT엔 그대로, ON CONFLICT엔 excluded(들어온 값)로 '반영만' 한다 —
        # 예전처럼 'ONLINE' 리터럴을 SQL에 못박지 않으므로, 도메인이 DISABLED 등
        # 비복구 전이를 도입해도 저장소는 손대지 않는다.
        hubs = HubRow.__table__
        nodes = NodeRow.__table__
        stmt = pg_insert(hubs).values(
            id=func.gen_random_uuid(),
            name=name,
            mac_address=mac_address,
            firmware_version=firmware_version,
            status=status,
            last_seen_at=func.now(),
            created_at=func.now(),
            updated_at=func.now(),
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[hubs.c.mac_address],
            set_={
                "status": stmt.excluded.status,
                "last_seen_at": func.now(),
                "updated_at": func.now(),
            },
        ).returning(*hubs.c)
        with self.session_factory() as session:
            row = session.execute(stmt).mappings().first()
            # node_count 상관 서브쿼리는 RETURNING에서 대상 행에 correlate되지 않으므로
            # (SQLAlchemy가 hubs를 서브쿼리 FROM에 끌어와 cartesian) 동일 트랜잭션에서
            # 값 동일한 count를 별도 조회해 채운다(구 RETURNING 서브쿼리와 결과 동일).
            node_count = session.execute(
                select(func.count()).select_from(nodes).where(nodes.c.hub_id == row["id"])
            ).scalar_one()
            session.commit()
        return self._hub({**row, "node_count": node_count})

    def upsert_node(
        self,
        hub_id: UUID,
        mac_address: str,
        node_type: str,
        firmware_version: str,
        status: DeviceStatus,
    ) -> Node:
        # upsert_hub와 동일 — 상태 전이(리포트 수신 = ONLINE)는 도메인이 결정하고,
        # 저장소는 넘겨받은 status를 반영만 한다(리터럴 'ONLINE' 매장 제거).
        nodes = NodeRow.__table__
        stmt = pg_insert(nodes).values(
            id=func.gen_random_uuid(),
            hub_id=hub_id,
            mac_address=mac_address,
            node_type=node_type,
            firmware_version=firmware_version,
            status=status,
            last_seen_at=func.now(),
            created_at=func.now(),
            updated_at=func.now(),
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[nodes.c.mac_address],
            set_={
                "hub_id": stmt.excluded.hub_id,
                "node_type": stmt.excluded.node_type,
                "firmware_version": stmt.excluded.firmware_version,
                "status": stmt.excluded.status,
                "last_seen_at": func.now(),
                "updated_at": func.now(),
            },
        ).returning(*nodes.c)
        with self.session_factory() as session:
            row = session.execute(stmt).mappings().first()
            session.commit()
        return self._node(row)

    # ------------------------------------------------------------------ #
    # Aircon CRUD                                                          #
    # ------------------------------------------------------------------ #

    def insert_aircon(
        self,
        store_id: UUID,
        name: str,
        brand: str,
        protocol: str,
        rated_kw: Decimal,
        model: Optional[str] = None,
        install_location: Optional[str] = None,
    ) -> Aircon:
        aircons = AirconRow.__table__
        try:
            with self.session_factory() as session:
                row = (
                    session.execute(
                        insert(aircons)
                        .values(
                            id=func.gen_random_uuid(),
                            store_id=store_id,
                            name=name,
                            brand=brand,
                            protocol=protocol,
                            rated_kw=rated_kw,
                            model=model,
                            install_location=install_location,
                            # 초기 status는 도메인 모델 default를 단일 진실원으로 참조(리터럴 'ACTIVE' 이중정의 제거).
                            status=Aircon.model_fields["status"].default.value,
                            created_at=func.now(),
                            updated_at=func.now(),
                        )
                        .returning(*aircons.c)
                    )
                    .mappings()
                    .first()
                )
                session.commit()
        except IntegrityError as exc:
            # SQLAlchemy 예외는 어댑터 경계에서 도메인 예외로 변환한다.
            # uq_aircons_store_id_name 위반만 409 — 다른 제약 위반은 그대로 전파.
            if "uq_aircons_store_id_name" in str(exc.orig):
                raise AppException(
                    DashboardErrorCode.DASHBOARD_AIRCON_NAME_TAKEN,
                    detail=f"이미 매장에서 사용 중인 에어컨 이름입니다: {name}",
                ) from exc
            raise
        return self._aircon(row)

    def update_aircon(self, store_id: UUID, aircon_id: UUID, fields: dict) -> Aircon:
        aircons = AirconRow.__table__
        # 가변필드 화이트리스트는 도메인(Aircon.MUTABLE_FIELDS)이 단일 소유 — 그 컬럼만 SET에 담는다.
        set_values = {col: fields[col] for col in Aircon.MUTABLE_FIELDS if col in fields}
        if not set_values:
            # 막는 곳은 라우터 DTO(UpdateAirconRequest, extra="forbid")뿐이다 — AirconService는
            # 에어컨 존재만 확인하고 필드는 검증하지 않는다(원래 "DTO/service에서 이미 막지만"이라
            # 적혀 있었으나 service는 막지 않는다. 2026-07-22 정정).
            # FIXME(계약 강화): 그래서 이 분기가 침묵 실패 지점이다 — 모르는 키만 담겨 오면
            #   에러가 아니라 현재 상태를 성공으로 반환한다. fields를 타입 있는 값객체로
            #   바꾸면 이 분기 자체가 불필요해진다(UpdateAirconUsecase docstring 참조).
            existing = self.find_aircon(store_id, aircon_id)
            if existing is None:
                raise AppException(DeviceErrorCode.AIRCON_NOT_FOUND)
            return existing
        try:
            with self.session_factory() as session:
                # 동적 f-string SET → Core update().values(**dict). 컬럼은 도메인 화이트리스트에서만,
                # 값은 바인딩 파라미터. WHERE는 id+store_id로 소유권 경계를 원자적으로 스코핑.
                row = (
                    session.execute(
                        update(aircons)
                        .where(aircons.c.id == aircon_id, aircons.c.store_id == store_id)
                        .values(**set_values, updated_at=func.now())
                        .returning(*aircons.c)
                    )
                    .mappings()
                    .first()
                )
                session.commit()
        except IntegrityError as exc:
            if "uq_aircons_store_id_name" in str(exc.orig):
                raise AppException(
                    DashboardErrorCode.DASHBOARD_AIRCON_NAME_TAKEN,
                    detail=f"이미 매장에서 사용 중인 에어컨 이름입니다: {fields.get('name')}",
                ) from exc
            raise
        if row is None:
            # 사전검증과 UPDATE 사이에 삭제/타 매장 이관된 경우(TOCTOU) — 500 대신 404.
            # WHERE에 store_id까지 걸려있어 소유권 경계가 원자적으로 보장된다.
            raise AppException(DeviceErrorCode.AIRCON_NOT_FOUND)
        return self._aircon(row)

    def delete_aircon(self, aircon_id: UUID) -> bool:
        """에어컨 hard delete.

        합의된 의미론(docs/api/dashboard-api.md): 노드 해제 후 레코드 hard delete.
        FK(NO ACTION)가 걸린 제어 흔적(명령/판단/제어요청/정책)을 같은 트랜잭션에서
        먼저 정리해야 한다 — 안 하면 명령 이력이 생긴 에어컨은 FK 위반으로 500.

        control 테이블(device_commands/control_decisions/dashboard_ac_control_requests/
        control_policies)은 다른 바운디드 컨텍스트 소유지만, "session=메서드" 경계
        아래서 원자 삭제를 보장하려면 이 한 트랜잭션 안에서 함께 정리해야 한다(별도
        control 저장소로 분리하면 트랜잭션이 쪼개져 원자성이 깨진다). 표현 방식만
        raw SQL → orm/control.py에 이미 매핑된 control 엔티티 기반 Core `delete()`로
        바꿔 문자열 SQL을 제거하고, 삭제 순서(FK 의존 순서)는 그대로 보존한다.
        """
        # FIXME(제어 재작성): 이 정리 목록이 낡았다 — aircons.id를 참조하는 FK는 6개인데
        #   여기서 4개만 지운다. 빠진 것: aircon_zone_influence
        #   (migrations/versions/20260705_0001_add_aircon_zone_influence.py:60,
        #    fk_aircon_zone_influence_aircon_id_aircons, ondelete=NO ACTION).
        #   나머지 1개 nodes는 usecase가 unpair_all로 선해제하므로 정상.
        #   지금 안 터지는 이유: aircon_zone_influence를 읽거나 쓰는 앱 코드가 0건이라
        #   (ORM 엔티티도 없다) 행이 생기지 않는다. TG-159 존 영향도 기능이 착지해
        #   행이 쌓이는 순간, 그 에어컨 삭제가 IntegrityError → 500이 된다.
        #   ⚠️ 위 docstring이 "왜 이 4개를 여기서 지워야 하는지"를 성실히 논증하는 바람에
        #   "이 목록이 완전한가"라는 질문이 가려졌다. 개별 서술은 전부 참인데 집합이 불완전했다.
        #
        # ✅ 해소(작업 M-3, 2026-07-27): 위 FIXME 자체가 이제 낡았다 — 목록은 완전하다.
        #   aircon_zone_influence 테이블이 20260714_0001_drop_qp_state_tables.py 로
        #   DROP 됐다(qp 상태저장 테이블 3개 철거). 그래서 aircons.id 를 참조하는
        #   live FK 는 6개가 아니라 5개다. 실측(pg_constraint, head 적용 DB):
        #     nodes                          ← usecase 가 unpair_all 로 선해제
        #     control_policies               ┐
        #     control_decisions              │ 여기서 지우는 4개
        #     device_commands                │
        #     dashboard_ac_control_requests  ┘
        #   TG-159 존 영향도 기능이 되살아나면 그때 다시 세야 한다.
        #   원문은 지우지 않는다 — "왜 그때 불완전하다고 판단했는지"가 사라지면
        #   같은 질문을 또 하게 된다.
        aircons = AirconRow.__table__
        commands = DeviceCommandRow.__table__
        decisions = ControlDecisionRow.__table__
        requests = DashboardAcControlRequestRow.__table__
        policies = ControlPolicyRow.__table__
        with self.session_factory() as session:
            # 삭제 순서가 곧 FK 의존 순서 — 자식(commands)→판단→요청→정책→부모(aircons).
            # device_commands는 aircon_id 직접 참조 + decision 경유 참조 둘 다 끊어야 한다.
            session.execute(
                delete(commands).where(
                    or_(
                        commands.c.aircon_id == aircon_id,
                        commands.c.decision_id.in_(
                            select(decisions.c.id).where(decisions.c.aircon_id == aircon_id)
                        ),
                    )
                )
            )
            session.execute(delete(decisions).where(decisions.c.aircon_id == aircon_id))
            session.execute(delete(requests).where(requests.c.aircon_id == aircon_id))
            session.execute(delete(policies).where(policies.c.aircon_id == aircon_id))
            result = session.execute(delete(aircons).where(aircons.c.id == aircon_id))
            session.commit()
        return result.rowcount > 0

    def find_aircon(self, store_id: UUID, aircon_id: UUID) -> Optional[Aircon]:
        aircons = AirconRow.__table__
        with self.session_factory() as session:
            row = (
                session.execute(
                    select(aircons).where(
                        aircons.c.id == aircon_id,
                        aircons.c.store_id == store_id,
                    )
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        return self._aircon(row)

    def find_aircon_by_id(self, aircon_id: UUID) -> Optional[Aircon]:
        aircons = AirconRow.__table__
        with self.session_factory() as session:
            row = session.execute(select(aircons).where(aircons.c.id == aircon_id)).mappings().first()
        if row is None:
            return None
        return self._aircon(row)

    def find_aircons_with_nodes(self, store_id: UUID) -> list[AirconWithNodesView]:
        # N+1 회피: 에어컨 목록 1쿼리 + 소속 노드 전량 1쿼리로 당겨 파이썬에서 조립.
        aircons = AirconRow.__table__
        nodes = NodeRow.__table__
        hubs = HubRow.__table__
        with self.session_factory() as session:
            aircon_rows = (
                session.execute(
                    select(aircons).where(aircons.c.store_id == store_id).order_by(aircons.c.created_at)
                )
                .mappings()
                .all()
            )

            if not aircon_rows:
                return []

            # uuid[] 캐스팅 raw SQL 제거 — Core `.in_()`이 UUID 목록을 바인딩 파라미터로
            # 펼쳐 준다(구 `= ANY(CAST(:ids AS uuid[]))`와 동일 결과, 문자열 캐스팅 불필요).
            aircon_ids = [row["id"] for row in aircon_rows]
            # 노드는 hub 경유로 store에 묶이므로 JOIN hubs로 매장 경계를 이중 확인.
            node_rows = (
                session.execute(
                    select(nodes)
                    .select_from(nodes.join(hubs, hubs.c.id == nodes.c.hub_id))
                    .where(
                        hubs.c.store_id == store_id,
                        nodes.c.aircon_id.in_(aircon_ids),
                    )
                )
                .mappings()
                .all()
            )

        # aircon_id → 노드 목록. 슬롯(센서/IR) 조립은 도메인(from_nodes)에 위임.
        nodes_by_aircon: dict[str, list[Node]] = {}
        for nr in node_rows:
            nodes_by_aircon.setdefault(str(nr["aircon_id"]), []).append(self._node(nr))

        return [
            AirconWithNodesView.from_nodes(self._aircon(ar), nodes_by_aircon.get(str(ar["id"]), []))
            for ar in aircon_rows
        ]

    def find_aircon_with_nodes(
        self,
        store_id: UUID,
        aircon_id: UUID,
    ) -> Optional[AirconWithNodesView]:
        aircons = AirconRow.__table__
        nodes = NodeRow.__table__
        with self.session_factory() as session:
            aircon_row = (
                session.execute(
                    select(aircons).where(
                        aircons.c.id == aircon_id,
                        aircons.c.store_id == store_id,
                    )
                )
                .mappings()
                .first()
            )

            if aircon_row is None:
                return None

            node_rows = session.execute(select(nodes).where(nodes.c.aircon_id == aircon_id)).mappings().all()

        return AirconWithNodesView.from_nodes(self._aircon(aircon_row), [self._node(nr) for nr in node_rows])

    # ------------------------------------------------------------------ #
    # Node                                                                 #
    # ------------------------------------------------------------------ #

    def find_node(self, node_id: UUID) -> Optional[Node]:
        nodes = NodeRow.__table__
        with self.session_factory() as session:
            row = session.execute(select(nodes).where(nodes.c.id == node_id)).mappings().first()
        if row is None:
            return None
        return self._node(row)

    def find_node_by_aircon_and_type(
        self,
        aircon_id: UUID,
        node_type: str,
    ) -> Optional[Node]:
        nodes = NodeRow.__table__
        with self.session_factory() as session:
            row = (
                session.execute(
                    select(nodes).where(
                        nodes.c.aircon_id == aircon_id,
                        nodes.c.node_type == node_type,
                    )
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        return self._node(row)

    def update_node_aircon(self, node_id: UUID, aircon_id: Optional[UUID]) -> None:
        nodes = NodeRow.__table__
        with self.session_factory() as session:
            session.execute(
                update(nodes)
                .where(nodes.c.id == node_id)
                # aircon_id=None이면 노드 매핑 해제(NULL) — 미할당 풀로 되돌림.
                .values(aircon_id=aircon_id, updated_at=func.now())
            )
            session.commit()

    def clear_nodes_by_aircon(self, aircon_id: UUID) -> int:
        nodes = NodeRow.__table__
        with self.session_factory() as session:
            result = session.execute(
                update(nodes)
                .where(nodes.c.aircon_id == aircon_id)
                .values(aircon_id=None, updated_at=func.now())
            )
            session.commit()
        return result.rowcount

    def find_unassigned_nodes(self, store_id: UUID) -> list[Node]:
        # 노드는 hub 경유로 store에 묶이므로 JOIN hubs로 매장 경계를 확인.
        nodes = NodeRow.__table__
        hubs = HubRow.__table__
        with self.session_factory() as session:
            rows = (
                session.execute(
                    select(nodes)
                    .select_from(nodes.join(hubs, hubs.c.id == nodes.c.hub_id))
                    .where(
                        hubs.c.store_id == store_id,
                        nodes.c.aircon_id.is_(None),
                    )
                    .order_by(nodes.c.created_at)
                )
                .mappings()
                .all()
            )
        return [self._node(r) for r in rows]

    # ------------------------------------------------------------------ #
    # Hub                                                                  #
    # ------------------------------------------------------------------ #

    def find_hub(self, store_id: UUID, hub_id: UUID) -> Optional[Hub]:
        hubs = HubRow.__table__
        with self.session_factory() as session:
            row = (
                session.execute(
                    select(hubs, self._node_count()).where(
                        hubs.c.id == hub_id,
                        hubs.c.store_id == store_id,
                    )
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        return self._hub(row)

    def find_hub_by_mac(self, mac_address: str) -> Optional[Hub]:
        hubs = HubRow.__table__
        with self.session_factory() as session:
            row = session.execute(select(hubs).where(hubs.c.mac_address == mac_address)).mappings().first()
        if row is None:
            return None
        return self._hub(row)

    def find_hub_by_id(self, hub_id: UUID) -> Optional[Hub]:
        hubs = HubRow.__table__
        with self.session_factory() as session:
            row = session.execute(select(hubs).where(hubs.c.id == hub_id)).mappings().first()
        if row is None:
            return None
        return self._hub(row)

    def find_hubs_by_store(self, store_id: UUID) -> list[Hub]:
        hubs = HubRow.__table__
        with self.session_factory() as session:
            rows = (
                session.execute(
                    select(hubs, self._node_count())
                    .where(hubs.c.store_id == store_id)
                    .order_by(hubs.c.created_at)
                )
                .mappings()
                .all()
            )
        return [self._hub(r) for r in rows]

    def find_hub_with_nodes(self, store_id: UUID, hub_id: UUID) -> Optional[HubWithNodesView]:
        hubs = HubRow.__table__
        nodes = NodeRow.__table__
        with self.session_factory() as session:
            hub_row = (
                session.execute(
                    select(hubs).where(
                        hubs.c.id == hub_id,
                        hubs.c.store_id == store_id,
                    )
                )
                .mappings()
                .first()
            )

            if hub_row is None:
                return None

            node_rows = (
                session.execute(select(nodes).where(nodes.c.hub_id == hub_id).order_by(nodes.c.created_at))
                .mappings()
                .all()
            )

        return HubWithNodesView(
            hub=self._hub(hub_row),
            nodes=[self._node(r) for r in node_rows],
        )

    def update_hub_store(self, hub_id: UUID, store_id: Optional[UUID]) -> None:
        hubs = HubRow.__table__
        with self.session_factory() as session:
            session.execute(
                update(hubs)
                .where(hubs.c.id == hub_id)
                # store_id=None이면 허브를 매장에서 떼어내 미등록 풀로 되돌림.
                .values(store_id=store_id, updated_at=func.now())
            )
            session.commit()

    def update_hub_name(self, hub_id: UUID, name: str) -> None:
        hubs = HubRow.__table__
        with self.session_factory() as session:
            session.execute(update(hubs).where(hubs.c.id == hub_id).values(name=name, updated_at=func.now()))
            session.commit()

    def find_unregistered_hubs(self) -> list[Hub]:
        # store_id IS NULL = 아직 매장에 배정 안 된 허브(온보딩 대기 풀).
        hubs = HubRow.__table__
        with self.session_factory() as session:
            rows = (
                session.execute(
                    select(hubs, self._node_count())
                    .where(hubs.c.store_id.is_(None))
                    .order_by(hubs.c.created_at)
                )
                .mappings()
                .all()
            )
        return [self._hub(r) for r in rows]

    def clear_nodes_aircon_by_hub(self, hub_id: UUID) -> int:
        nodes = NodeRow.__table__
        with self.session_factory() as session:
            result = session.execute(
                update(nodes)
                .where(
                    nodes.c.hub_id == hub_id,
                    nodes.c.aircon_id.isnot(None),
                )
                .values(aircon_id=None, updated_at=func.now())
            )
            session.commit()
        return result.rowcount
