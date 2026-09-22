"""adapters/outbound · PostgresRepository — `DeviceQueries` 의 Postgres 구현."""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.engine import RowMapping
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.support.device_row_converters import (
    to_aircon,
    to_device,
    to_displayed_hub,
    to_displayed_node,
)
from app.core.adapters.outbound.persistence.orm.device import (
    AirconRow,
    DeviceRow,
    HubRow,
    NodeRow,
)
from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.ports.queries.device_queries import DeviceQueries
from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.ports.contracts.composite import AirconWithNodesView, HubWithNodesView
from app.core.ports.contracts.device import (
    DeviceInventoryPageView,
    DeviceInventoryView,
    DevicePlacementView,
)


class PostgresDeviceQueries(DeviceQueries):
    """정본 저장소 셋(`PostgresAirconRepository`·`PostgresHubRepository`·
    `PostgresNodeRepository`)과 같은 `sessionmaker`를 받는다. 임계는 여기만 둘 다 받는다 —
    이 구현은 허브+노드를 한 투영에 함께 세우기 때문이고, 정본 쪽은 갈린 뒤 각자 자기
    엔티티 임계 하나씩만 받는다(에어컨은 아예 안 받는다). 두 임계 모두 운영 튜닝용
    주입값이다 — 기본값·판정 규칙은 도메인 `Hub`·`Node` 엔티티 소유(노드=센서 리포트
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
        offline_threshold_seconds: int = Node.OFFLINE_THRESHOLD_SECONDS,
        hub_offline_threshold_seconds: int = Hub.OFFLINE_THRESHOLD_SECONDS,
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

    # ------------------------------------------------------------------ #
    # 기기 대장 재고 목록                                                   #
    # ------------------------------------------------------------------ #

    def list_devices(
        self,
        *,
        device_type: Optional[DeviceType] = None,
        deployed: Optional[bool] = None,
        retired: bool = False,
        limit: int = 50,
    ) -> DeviceInventoryPageView:
        # 대장 한 줄에 "지금 어느 매장에 나가 있나" 를 얹는다. 정본 저장소가 이 모양을
        # 못 주는 근거는 포트 docstring — 매장은 `devices` 의 컬럼이 아니라 조인이다.
        devices = DeviceRow.__table__
        hubs = HubRow.__table__
        nodes = NodeRow.__table__
        stores = StoreRow.__table__
        # 노드의 매장은 자기 컬럼이 아니라 **상위 허브**가 안다(`nodes.hub_id → hubs.store_id`).
        # 그래서 같은 테이블을 두 번 건다 — 물건이 허브일 때의 배치 줄과, 물건이 노드일 때
        # 그 노드를 물고 있는 허브.
        node_hubs = hubs.alias("node_hubs")

        # 한 MAC 이 `hubs`·`nodes` 양쪽에 못 들어간다(복합 FK, 설계 제약 C2). 그래서 이
        # 조인이 대장 한 줄을 여러 줄로 부풀리지 않고, 아래 count 도 부풀지 않는다.
        placement = (
            devices.outerjoin(hubs, hubs.c.mac_address == devices.c.mac_address)
            .outerjoin(nodes, nodes.c.mac_address == devices.c.mac_address)
            .outerjoin(node_hubs, node_hubs.c.id == nodes.c.hub_id)
        )
        source = placement.outerjoin(
            stores,
            stores.c.id == func.coalesce(hubs.c.store_id, node_hubs.c.store_id),
        )

        # 배치 여부는 **배치 줄의 존재**다. 매장 유무가 아니다 — 어느 매장에도 안 붙은
        # 허브도 이미 논리단말로 서 있어서 창고에 있는 물건과 같지 않다.
        #
        # 노드는 `nodes` 행의 존재가 아니라 **그 행이 허브까지 이어졌는가**(`hub_id` 가
        # 실제 허브를 가리키는가)로 잰다 — `find_device_placement` 와 같은 기준이다.
        # `nodes.hub_id` 가 nullable(뗀 노드)이 된 뒤로 행은 있는데 허브가 없는 경우가
        # 실재해, 행 존재만 보면 뗀 노드가 배치 중으로 잘못 보인다. `node_hubs` 는 이미
        # `nodes.hub_id` 로 조인해 둔 별칭이라, 그 조인이 살아있는지(`id IS NOT NULL`)를
        # 보면 된다.
        is_deployed = hubs.c.mac_address.isnot(None) | node_hubs.c.id.isnot(None)

        conditions = [
            devices.c.retired_at.isnot(None) if retired else devices.c.retired_at.is_(None),
        ]
        if device_type is not None:
            # 어휘 → 저장 문자열. 컬럼이 `text` 라 값으로 내려보낸다(리터럴을 하드코딩하지 않는다).
            conditions.append(devices.c.device_type == device_type.value)
        if deployed is not None:
            conditions.append(is_deployed if deployed else ~is_deployed)

        with self.session_factory() as session:
            total = session.execute(select(func.count()).select_from(source).where(*conditions)).scalar_one()
            rows = (
                session.execute(
                    select(
                        *devices.c,
                        stores.c.id.label("store_id"),
                        stores.c.name.label("store_name"),
                    )
                    .select_from(source)
                    .where(*conditions)
                    # 정본 `find_all` 과 같은 "먼저 등록한 것이 먼저" 순서에 PK 를 덧대
                    # 동시각 등록의 순서까지 못박는다 — 잘라 내보내는 목록이라 순서가
                    # 흔들리면 같은 요청이 다른 페이지를 준다.
                    .order_by(devices.c.created_at, devices.c.mac_address)
                    .limit(limit)
                )
                .mappings()
                .all()
            )

        return DeviceInventoryPageView(
            items=[
                DeviceInventoryView(
                    device=to_device(row),
                    store_id=row["store_id"],
                    store_name=row["store_name"],
                )
                for row in rows
            ],
            total=total,
        )

    # ------------------------------------------------------------------ #
    # 물건 하나의 배치 줄                                                   #
    # ------------------------------------------------------------------ #

    def find_device_placement(self, *, mac_address: MacAddress) -> Optional[DevicePlacementView]:
        hubs = HubRow.__table__
        nodes = NodeRow.__table__
        stores = StoreRow.__table__

        # 두 갈래를 한 번에 묻는다 — 물건이 허브면 자기 배치 줄이 `hubs` 에 있고, 노드면
        # `nodes` 에 있고 허브는 그 위에 있다. 한 MAC 이 양쪽에 못 들어가므로(복합 FK,
        # 설계 제약 C2) 이 UNION 은 최대 한 줄이다.
        #
        # 값객체를 저장 표기(text)로 푼다 — 바인딩되는 것은 언제나 canonical 문자열이다.
        mac = mac_address.value
        as_hub = select(
            hubs.c.id.label("hub_id"),
            hubs.c.name.label("hub_name"),
            hubs.c.store_id.label("store_id"),
        ).where(hubs.c.mac_address == mac)
        as_node = (
            select(
                hubs.c.id.label("hub_id"),
                hubs.c.name.label("hub_name"),
                hubs.c.store_id.label("store_id"),
            )
            .select_from(nodes.join(hubs, hubs.c.id == nodes.c.hub_id))
            .where(nodes.c.mac_address == mac)
        )
        placement = as_hub.union_all(as_node).subquery("placement")

        # 매장 이름은 또 한 겹 밖이다 — 허브가 어느 매장에도 안 붙어 있을 수 있어
        # (`hubs.store_id` 가 nullable) outer join 이다. 그때도 배치는 배치다.
        statement = select(
            placement.c.hub_id,
            placement.c.hub_name,
            placement.c.store_id,
            stores.c.name.label("store_name"),
        ).select_from(placement.outerjoin(stores, stores.c.id == placement.c.store_id))

        with self.session_factory() as session:
            # `.first()` 가 아니라 `.one_or_none()` — 이 슬롯은 "최대 한 줄"을 반환형
            # (`| None`)으로 주장하고, 그 주장을 지지하는 것이 복합 FK 다. 두 줄이 나오면
            # 그 제약이 무너진 날이므로 조용히 첫 줄을 돌려주면 안 된다.
            row = session.execute(statement).mappings().one_or_none()

        if row is None:
            return None
        return DevicePlacementView(
            hub_id=row["hub_id"],
            hub_name=row["hub_name"],
            store_id=row["store_id"],
            store_name=row["store_name"],
        )
