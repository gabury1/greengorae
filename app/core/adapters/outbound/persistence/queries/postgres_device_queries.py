"""adapters/outbound · PostgresRepository — `DeviceQueries` 의 Postgres 구현."""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.engine import RowMapping
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.support.device_row_converters import (
    to_aircon,
    to_displayed_hub,
    to_displayed_node,
)
from app.core.adapters.outbound.persistence.orm.device import (
    AirconRow,
    HubRow,
    NodeRow,
)
from app.core.ports.queries.device_queries import DeviceQueries
from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.ports.contracts.composite import AirconWithNodesView, HubWithNodesView
from app.core.domain.services.device.offline_status_service import OfflineStatusService


class PostgresDeviceQueries(DeviceQueries):
    """정본 저장소 셋(`PostgresAirconRepository`·`PostgresHubRepository`·
    `PostgresNodeRepository`)과 같은 `sessionmaker`를 받는다. 임계는 여기만 둘 다 받는다 —
    이 구현은 허브+노드를 한 투영에 함께 세우기 때문이고, 정본 쪽은 갈린 뒤 각자 자기
    엔티티 임계 하나씩만 받는다(에어컨은 아예 안 받는다). 두 임계 모두 운영 튜닝용
    주입값이다 — 기본값·판정 규칙은 도메인 `OfflineStatusService` 소유(노드=센서 리포트
    주기, 허브=heartbeat 주기).

    전부 읽기 메서드라 `write_tx()`를 쓰지 않는다 — `session_factory()`를 직접 열어
    커밋 없이 `with` 종료 시 Session.close()의 암묵적 rollback으로 닫힌다(정본 쪽
    "메서드 하나 = Session 하나" 경계 그대로).

    엔티티 변환은 `device_row_converters`(접두사 없는 공유 모듈)에 있다 — 정본 구현과
    조회 구현은 파일 단위 독립성 계약 때문에 서로를 import 할 수 없어서다.
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        offline_threshold_seconds: int = OfflineStatusService.NODE_OFFLINE_THRESHOLD_SECONDS,
        hub_offline_threshold_seconds: int = OfflineStatusService.HUB_OFFLINE_THRESHOLD_SECONDS,
    ):
        self.session_factory = session_factory
        self.offline_threshold_seconds = offline_threshold_seconds
        self.hub_offline_threshold_seconds = hub_offline_threshold_seconds

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    # 표시 판정(lazy 오프라인)은 여기 몫이다 — 조회는 화면에만 나가고 쓰기로 되돌아가지
    # 않으므로 `status` 자리에 판정값을 담아도 DB 로 굳지 않는다. 정본 저장소 쪽은
    # 저장값 그대로 복원한다(`to_hub`/`to_node`).
    def _hub(self, row: RowMapping) -> Hub:
        return to_displayed_hub(row, self.hub_offline_threshold_seconds)

    def _node(self, row: RowMapping) -> Node:
        return to_displayed_node(row, self.offline_threshold_seconds)

    @staticmethod
    def _aircon(row: RowMapping) -> Aircon:
        return to_aircon(row)

    # ------------------------------------------------------------------ #
    # Aircon + nodes                                                       #
    # ------------------------------------------------------------------ #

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
    # Hub + nodes                                                          #
    # ------------------------------------------------------------------ #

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
