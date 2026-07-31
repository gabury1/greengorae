"""NodeRepository 포트의 Postgres 구현 어댑터."""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.common.error import AppException, DeviceErrorCode
from app.core.adapters.outbound.persistence.device_row_converters import (
    to_displayed_node,
    to_node,
)
from app.core.adapters.outbound.persistence.orm.device import (
    HubRow,
    NodeRow,
)
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.ports.repositories.node_repository import NodeRepository
from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.node import Node
from app.core.domain.services.device.offline_status_service import OfflineStatusService


class PostgresNodeRepository(NodeRepository):
    """엔진 대신 container 소유의 단일 `sessionmaker`를 주입받는다(auth 저장소와 동형).

    메서드 하나 = `Session` 하나(open → commit/rollback → close) — 구 "메서드=
    트랜잭션"(`engine.begin()`/`engine.connect()`) 경계를 그대로 보존한다. 쓰기
    메서드는 `write_tx()`(persistence/write_tx.py)로 열어 정상 종료 시 커밋하고,
    읽기 메서드는 `session_factory()`를 직접 열어 커밋 없이 `with` 종료 시
    Session.close()의 암묵적 rollback으로 닫힌다 — 메서드가 어느 헬퍼를 쓰는지가
    곧 그 메서드의 읽기/쓰기 구분이다.
    순수 CRUD·단건 SELECT는 SQLAlchemy Core `select()`/`insert()`/`update()`
    표현식(ORM 엔티티 `__table__`)으로 수행한다. upsert는 Postgres dialect
    `pg_insert().on_conflict_do_update()` 표현식으로 수행한다 — raw `text()`는 없다.

    `HubRow.__table__`을 읽기용으로만 쓴다(find_unassigned_nodes의 매장 경계 조인).
    ORM 테이블은 독립성 계약 노드가 아니므로 교차가 아니다 — 저장소끼리는 여전히
    서로 모른다.

    허브 임계(`hub_offline_threshold_seconds`)는 받지 않는다 — 여기서 세우는 엔티티는
    Node 뿐이라 `offline_threshold_seconds` 하나만 쓴다. 안 쓰는 인자를 계속 받으면
    조립기가 그걸 넘기다 TypeError 로 터진다(PostgresStoreRepository 선례).
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        offline_threshold_seconds: int = OfflineStatusService.NODE_OFFLINE_THRESHOLD_SECONDS,
    ):
        self.session_factory = session_factory
        # 오프라인 판정 임계 — 운영 튜닝용 주입값(기본값·판정 규칙은 도메인
        # OfflineStatusService 소유). 노드=센서 리포트 주기.
        self.offline_threshold_seconds = offline_threshold_seconds

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    def _node(self, row: RowMapping) -> Node:
        """정본 복원 — `status` 는 저장값 그대로. U 슬롯이 쓸 자리다.

        표시 판정을 여기에 담으면 `uq_nodes_active_aircon_type`(술어
        `status in ('ONLINE','PROVISIONING')`)이 무력해진다 — 통짜 UPDATE 로 굳은
        `OFFLINE` 은 부분 유니크에서 빠져 같은 슬롯에 노드 둘이 앉는다.
        """
        return to_node(row)

    def _displayed_node(self, row: RowMapping) -> Node:
        """표시용 사본 — lazy 오프라인 판정을 `status` 에 담는다. **읽기 전용.**

        `find_unassigned_nodes` 의 결과가 DTO 없이 그대로 응답 본문이 된다
        (`GET /stores/{id}/nodes/unassigned`). 표시 갈래를 조회 포트로 옮기는 것은
        작업표 #4 Node 카드(`find_all`) 몫이다.
        """
        return to_displayed_node(row, self.offline_threshold_seconds)

    # ------------------------------------------------------------------ #
    # Upsert                                                               #
    # ------------------------------------------------------------------ #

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
        with write_tx(self.session_factory) as session:
            row = session.execute(stmt).mappings().first()
        # 저장값 그대로 복원한다. 표시 판정을 태워도 결과가 같다 — 방금 `last_seen_at`을
        # `now()`로 썼으므로 임계 안이다. 같은 값이면 담지 않는 쪽을 고른다.
        return self._node(row)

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
        try:
            with write_tx(self.session_factory) as session:
                session.execute(
                    update(nodes)
                    .where(nodes.c.id == node_id)
                    # aircon_id=None이면 노드 매핑 해제(NULL) — 미할당 풀로 되돌림.
                    .values(aircon_id=aircon_id, updated_at=func.now())
                )
        except IntegrityError as exc:
            # 격자 G-2: `uq_nodes_active_aircon_type`(에어컨당 살아있는 노드는 타입별 1개)
            # 위반을 안 잡아 500 이 나가고 있었다. 정상 경로는 usecase 가 `unpair_slot` 으로
            # 슬롯을 먼저 비우지만, 그 조회와 이 UPDATE 사이에 다른 요청이 끼면(TOCTOU)
            # 둘 다 붙어 제약이 걸린다 — 경쟁을 막는 것은 DB 이고, 여기서는 그 사실을
            # 도메인 실패로 번역만 한다.
            if "uq_nodes_active_aircon_type" in str(exc.orig):
                raise AppException(DeviceErrorCode.AIRCON_NODE_SLOT_TAKEN) from exc
            raise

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
        # 표시 변환 — 이 목록이 DTO 없이 그대로 응답 본문이 된다.
        return [self._displayed_node(r) for r in rows]

    def clear_nodes_aircon_by_hub(self, hub_id: UUID) -> int:
        nodes = NodeRow.__table__
        with write_tx(self.session_factory) as session:
            result = session.execute(
                update(nodes)
                .where(
                    nodes.c.hub_id == hub_id,
                    nodes.c.aircon_id.isnot(None),
                )
                .values(aircon_id=None, updated_at=func.now())
            )
        return result.rowcount
