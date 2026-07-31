"""HubRepository 포트의 Postgres 구현 어댑터."""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.device_row_converters import (
    to_displayed_hub,
    to_hub,
)
from app.core.adapters.outbound.persistence.orm.device import (
    HubRow,
    NodeRow,
)
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.hub import Hub
from app.core.domain.services.device.offline_status_service import OfflineStatusService


class PostgresHubRepository(HubRepository):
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

    `NodeRow.__table__`을 읽기용으로만 쓴다(node_count 상관 서브쿼리). ORM 테이블은
    독립성 계약 노드가 아니므로 교차가 아니다 — 저장소끼리는 여전히 서로 모른다.

    노드 임계(`offline_threshold_seconds`)는 받지 않는다 — 여기서 세우는 엔티티는 Hub
    뿐이라 `hub_offline_threshold_seconds` 하나만 쓴다. 안 쓰는 인자를 계속 받으면
    조립기가 그걸 넘기다 TypeError 로 터진다(PostgresStoreRepository 선례).
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        hub_offline_threshold_seconds: int = OfflineStatusService.HUB_OFFLINE_THRESHOLD_SECONDS,
    ):
        self.session_factory = session_factory
        # 오프라인 판정 임계 — 운영 튜닝용 주입값(기본값·판정 규칙은 도메인
        # OfflineStatusService 소유). 허브=heartbeat 주기.
        self.hub_offline_threshold_seconds = hub_offline_threshold_seconds

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    def _hub(self, row: RowMapping) -> Hub:
        """정본 복원 — `status` 는 저장값 그대로. U 슬롯이 쓸 자리다."""
        return to_hub(row)

    def _displayed_hub(self, row: RowMapping) -> Hub:
        """표시용 사본 — lazy 오프라인 판정을 `status` 에 담는다. **읽기 전용.**

        이 어댑터에 표시 변환이 남아 있는 이유: 아래 세 메서드의 결과가 DTO 없이
        그대로 응답 본문이 된다(`GET /stores/{id}/hubs` · `GET /hubs/unregistered` ·
        `POST /stores/{id}/hubs` 의 `hub_service.register`). 여기서 표시 판정을 걷으면
        화면의 오프라인 표시가 사라진다 — 그건 이 항목의 범위가 아니다(작업표 #3 Hub 카드가
        `find_all` 로 슬롯화할 때 표시 갈래를 조회 포트로 옮긴다).
        쓰기로 되돌아가는 경로(U 의 복원)는 `_hub` 를 쓴다.
        """
        return to_displayed_hub(row, self.hub_offline_threshold_seconds)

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
        with write_tx(self.session_factory) as session:
            row = session.execute(stmt).mappings().first()
            # node_count 상관 서브쿼리는 RETURNING에서 대상 행에 correlate되지 않으므로
            # (SQLAlchemy가 hubs를 서브쿼리 FROM에 끌어와 cartesian) 동일 트랜잭션에서
            # 값 동일한 count를 별도 조회해 채운다(구 RETURNING 서브쿼리와 결과 동일).
            node_count = session.execute(
                select(func.count()).select_from(nodes).where(nodes.c.hub_id == row["id"])
            ).scalar_one()
        # 저장값 그대로 복원한다. 표시 판정을 태워도 결과가 같다 — 방금 `last_seen_at`을
        # `now()`로 썼으므로 임계 안이다. 같은 값이면 담지 않는 쪽을 고른다.
        return self._hub({**row, "node_count": node_count})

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
        # 표시 변환 — `hub_service.register` 가 이 엔티티의 사본을 그대로 응답으로 싣는다.
        return self._displayed_hub(row)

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
        # 표시 변환 — 이 목록이 DTO 없이 그대로 응답 본문이 된다.
        return [self._displayed_hub(r) for r in rows]

    def update_hub_store(self, hub_id: UUID, store_id: Optional[UUID]) -> None:
        hubs = HubRow.__table__
        with write_tx(self.session_factory) as session:
            session.execute(
                update(hubs)
                .where(hubs.c.id == hub_id)
                # store_id=None이면 허브를 매장에서 떼어내 미등록 풀로 되돌림.
                .values(store_id=store_id, updated_at=func.now())
            )

    def update_hub_name(self, hub_id: UUID, name: str) -> None:
        hubs = HubRow.__table__
        with write_tx(self.session_factory) as session:
            session.execute(update(hubs).where(hubs.c.id == hub_id).values(name=name, updated_at=func.now()))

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
        # 표시 변환 — 이 목록이 DTO 없이 그대로 응답 본문이 된다.
        return [self._displayed_hub(r) for r in rows]
