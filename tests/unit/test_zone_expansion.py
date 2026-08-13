"""존 펼치기(`ZoneExpansionService`)의 단위 테스트 — Fake 포트 둘로 돈다.

재는 것은 **두 홉의 경계**다: 존에 배정된 에어컨(`aircons.zone_id`)에서 그 에어컨에 물린
IR 노드(`nodes.aircon_id`)까지 가는 동안 무엇이 남고 무엇이 빠지는가. SOMA 12F 의 실제
형태(존 하나에 에어컨 둘)가 IR 노드 둘로 펴지는 것이 기준선이고, 나머지는 그 경로가
얇아지는 자리들이다 — IR 이 안 붙은 에어컨, 배정 0인 존, 접힌 존, 비가동 에어컨, 그리고
남의 매장 것이 섞여 드는 경우.

**여기서 안 재는 것**: 발행 SQL과 실제 조인(`tests/unit/test_zone_repository_contract.py` ·
`tests/integration/test_postgres_zone_repository_db.py`)과 명령 발행(축 2·3 — 이 서비스는
대상 목록만 낸다).

NOTE 조회 포트 대역을 이 파일에 따로 세운다. `tests/unit/test_zone_usecases.py` 에도 같은
    이름의 대역이 있지만 **일부러 다르게 군다** — 이쪽은 남의 매장 에어컨을 안 거른다
    (그 클래스 docstring). 공유하면 아래 "다른 매장" 테스트가 서비스가 아니라 대역을
    재게 된다.
"""

from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID, uuid4

import pytest

from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.enums.aircon_status import AirconStatus
from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.node import Node
from app.core.domain.models.zone.enums.zone_status import ZoneStatus
from app.core.domain.models.zone.zone import Zone
from app.core.domain.services.zone.zone_expansion_service import ZoneExpansionService
from app.core.ports.contracts.zone import ZoneWithAirconsView
from app.core.ports.queries.zone_queries import ZoneQueries
from tests.conftest import FakeDeviceRepository, FakeZoneRepository, make_aircon, make_hub, make_node

NOW = datetime(2026, 8, 14, 9, 0, 0, tzinfo=timezone.utc)


class FakeZoneQueries(ZoneQueries):
    """조회 포트 대역 — 정본 대역(`FakeZoneRepository`)의 배정을 읽어 투영을 만든다.

    배정을 두 벌로 들지 않는다(실물도 같은 `aircons.zone_id` 를 본다). 정렬은 실 어댑터와
    같은 `created_at` 오름차순이다 — 순서를 대역이 다르게 정하면 "에어컨 순서대로 편다"는
    계약을 이 파일에서 잴 수 없다.

    NOTE **에어컨에 매장 술어를 일부러 안 건다.** 실 어댑터
        (`postgres_zone_queries`)는 `aircons.store_id` 를 함께 걸어 남의 매장 에어컨을
        투영에서 빼지만, 여기서 대역이 미리 빼 버리면 "남의 매장 노드가 새지 않는다"가
        서비스의 성질인지 대역의 성질인지 갈리지 않는다. 그 행 자체는 DB 가 막지 않는다 —
        `aircons.zone_id` 에 걸린 FK 는 존만 가리키고 매장 일치는 안 본다.
    """

    def __init__(self, repository: FakeZoneRepository, aircons: dict[UUID, Aircon]):
        self.repository = repository
        self.aircons = aircons

    def find_zones_with_aircons(self, store_id: UUID) -> list[ZoneWithAirconsView]:
        return [self._view(zone) for zone in self.repository.find_all(store_id=store_id)]

    def find_zone_with_aircons(self, store_id: UUID, zone_id: UUID) -> Optional[ZoneWithAirconsView]:
        zone = self.repository.find(store_id=store_id, zone_id=zone_id)
        return self._view(zone) if zone is not None else None

    def _view(self, zone: Zone) -> ZoneWithAirconsView:
        assigned = [
            aircon
            for aircon in self.aircons.values()
            if self.repository.assignments.get(aircon.id) == zone.id
        ]
        assigned.sort(key=lambda aircon: aircon.created_at)
        return ZoneWithAirconsView(zone=zone, aircons=assigned)


class World:
    """매장 하나 · 허브 하나 · 존 하나가 선 세상. 에어컨과 노드는 테스트가 붙인다."""

    def __init__(self, state: FakeDeviceRepository, zone_repository: FakeZoneRepository):
        self.state = state
        self.zone_repository = zone_repository
        self.store_id = uuid4()
        self.hub = make_hub(store_id=self.store_id, mac_address="AA:BB:CC:DD:EE:10")
        self.state.hubs[self.hub.id] = self.hub
        self.zone = self.open_zone("컴퓨터존")
        self._mac_seq = 0x20
        self._created_seq = 0

    def open_zone(self, name: str, *, store_id: Optional[UUID] = None) -> Zone:
        zone = Zone.provision(store_id=store_id or self.store_id, name=name, now=NOW)
        self.zone_repository.zones[zone.id] = zone
        return zone

    def _next_mac(self) -> str:
        self._mac_seq += 1
        return f"AA:BB:CC:DD:EE:{self._mac_seq:02X}"

    def _next_created_at(self) -> datetime:
        # 심는 순서대로 생성 시각을 벌린다 — 정렬 계약을 재려면 시각이 갈려 있어야 한다.
        self._created_seq += 1
        return NOW + timedelta(minutes=self._created_seq)

    def add_aircon(
        self,
        *,
        zone: Optional[Zone] = None,
        store_id: Optional[UUID] = None,
        hub_id: Optional[UUID] = None,
        name: str = "에어컨",
        status: AirconStatus = AirconStatus.ACTIVE,
        ir_nodes: int = 1,
        sensor_node: bool = True,
    ) -> tuple[Aircon, list[Node]]:
        """에어컨 한 대와 거기 물린 노드들을 심는다. 붙은 IR 노드를 순서대로 함께 돌려준다."""
        created_at = self._next_created_at()
        aircon = make_aircon(
            store_id or self.store_id,
            name=name,
            status=status,
            created_at=created_at,
            updated_at=created_at,
        )
        self.state.aircons[aircon.id] = aircon
        self.zone_repository.aircon_store[aircon.id] = aircon.store_id
        if zone is not None:
            self.zone_repository.assignments[aircon.id] = zone.id
        if sensor_node:
            self.add_node(aircon=aircon, hub_id=hub_id, node_type=NodeType.SENSOR_NODE)
        attached = [
            self.add_node(aircon=aircon, hub_id=hub_id, node_type=NodeType.IR_NODE) for _ in range(ir_nodes)
        ]
        return aircon, attached

    def add_node(
        self,
        *,
        aircon: Optional[Aircon] = None,
        hub_id: Optional[UUID] = None,
        node_type: NodeType = NodeType.IR_NODE,
    ) -> Node:
        created_at = self._next_created_at()
        node = make_node(
            hub_id or self.hub.id,
            aircon_id=aircon.id if aircon is not None else None,
            node_type=node_type,
            mac_address=self._next_mac(),
            created_at=created_at,
            updated_at=created_at,
        )
        self.state.nodes[node.id] = node
        return node

    def add_foreign_hub(self) -> tuple[UUID, UUID]:
        """다른 매장과 그 매장 허브. 남의 매장 노드를 심을 자리다."""
        store_id = uuid4()
        hub = make_hub(store_id=store_id, mac_address="BB:BB:CC:DD:EE:10")
        self.state.hubs[hub.id] = hub
        return store_id, hub.id


@pytest.fixture
def world(fake_repo, fake_zone_repo) -> World:
    return World(fake_repo, fake_zone_repo)


@pytest.fixture
def service(world, fake_node_repo, fake_zone_repo) -> ZoneExpansionService:
    return ZoneExpansionService(
        zone_queries=FakeZoneQueries(fake_zone_repo, world.state.aircons),
        node_repository=fake_node_repo,
    )


def test_에어컨_두대인_존은_IR_노드_둘로_펴진다(world, service):
    """SOMA 12F 의 실제 형태 — 존 하나에 에어컨 둘, IR 노드 둘이 나온다."""
    _, first = world.add_aircon(zone=world.zone, name="I3")
    _, second = world.add_aircon(zone=world.zone, name="I4")

    targets = service.expand_to_ir_nodes(world.store_id, world.zone.id)

    # 순서는 에어컨 생성순 — 부르는 쪽이 목록 순서로 발행 순서를 정할 수 있어야 한다.
    assert [node.id for node in targets] == [first[0].id, second[0].id]
    assert {node.node_type for node in targets} == {NodeType.IR_NODE}


def test_센서_노드는_대상이_아니다(world, service):
    """같은 에어컨에 붙은 센서 노드가 발행 대상으로 새지 않는다."""
    aircon, ir = world.add_aircon(zone=world.zone, name="I3")
    sensor_ids = {
        node.id
        for node in world.state.nodes.values()
        if node.aircon_id == aircon.id and node.node_type is NodeType.SENSOR_NODE
    }
    assert sensor_ids, "센서 노드가 안 심겼으면 이 테스트는 아무것도 안 재고 있다"

    targets = service.expand_to_ir_nodes(world.store_id, world.zone.id)

    assert [node.id for node in targets] == [ir[0].id]


def test_IR_노드가_없는_에어컨은_빠지고_나머지만_나온다(world, service):
    """배정은 됐는데 IR 이 안 붙은 에어컨 — 조용히 빠지고 존 전체가 죽지는 않는다."""
    world.add_aircon(zone=world.zone, name="I3", ir_nodes=0)
    _, paired = world.add_aircon(zone=world.zone, name="I4")

    targets = service.expand_to_ir_nodes(world.store_id, world.zone.id)

    assert [node.id for node in targets] == [paired[0].id]


def test_IR_노드가_하나도_없으면_빈_목록이다(world, service):
    """본죽 안양성원점의 형태 — 에어컨은 있는데 노드가 0개다(첫 데이터에서 뺀 그 매장)."""
    world.add_aircon(zone=world.zone, name="홀", ir_nodes=0, sensor_node=False)
    world.add_aircon(zone=world.zone, name="주방", ir_nodes=0, sensor_node=False)

    assert service.expand_to_ir_nodes(world.store_id, world.zone.id) == []


def test_배정_에어컨이_0인_존은_노드를_묻지도_않는다(world, service, fake_node_repo):
    """빈 존 — 답이 이미 정해졌으므로 노드 조회가 아예 안 나간다."""
    # 매장에 IR 노드는 있다. 그런데도 빈 목록이어야 "존 배정을 실제로 본다"가 성립한다.
    world.add_aircon(name="미배정", ir_nodes=1)
    calls: list[dict] = []
    original = fake_node_repo.find_all

    def spy(**kwargs):
        calls.append(kwargs)
        return original(**kwargs)

    fake_node_repo.find_all = spy

    assert service.expand_to_ir_nodes(world.store_id, world.zone.id) == []
    assert calls == []


def test_없는_존과_타_매장_존은_빈_목록이다(world, service):
    """부재를 예외가 아니라 값으로 말한다 — 존 전용 에러코드가 서기 전 계약 그대로."""
    foreign_store_id, _ = world.add_foreign_hub()
    foreign_zone = world.open_zone("남의 라운지", store_id=foreign_store_id)

    assert service.expand_to_ir_nodes(world.store_id, uuid4()) == []
    # 남의 매장 존을 자기 매장 경계로 물으면 조회 포트가 None 을 준다.
    assert service.expand_to_ir_nodes(world.store_id, foreign_zone.id) == []


def test_다른_매장_에어컨이_배정돼_있어도_그_노드는_안_나온다(world, service):
    """투영이 남의 매장 에어컨을 실어 와도 IR 이 그쪽으로 새지 않는다.

    실 어댑터는 투영 단계에서 이미 그 행을 뺀다. 그 술어가 언젠가 느슨해져도 명령이 남의
    매장으로 나가면 안 되므로, 노드 조회의 매장 경계(`hubs` 조인)가 두 번째 자물쇠다.
    """
    _, own = world.add_aircon(zone=world.zone, name="I3")
    foreign_store_id, foreign_hub_id = world.add_foreign_hub()
    foreign_aircon, foreign_ir = world.add_aircon(
        zone=world.zone,
        store_id=foreign_store_id,
        hub_id=foreign_hub_id,
        name="남의 에어컨",
    )
    # 전제 확인 — 투영은 남의 매장 에어컨을 실제로 들고 온다(대역이 미리 안 걸렀다).
    view = service.zone_queries.find_zone_with_aircons(world.store_id, world.zone.id)
    assert foreign_aircon.id in {aircon.id for aircon in view.aircons}

    targets = service.expand_to_ir_nodes(world.store_id, world.zone.id)

    assert [node.id for node in targets] == [own[0].id]
    assert foreign_ir[0].id not in {node.id for node in targets}


def test_접힌_존은_펴지_않는다(world, service, fake_zone_repo):
    """`ZoneStatus.is_controllable` 이 거짓이면 소속 에어컨이 살아 있어도 대상이 0이다."""
    world.add_aircon(zone=world.zone, name="I3")
    folded = world.zone.model_copy(deep=True)
    folded.deactivate(now=NOW)
    fake_zone_repo.zones[folded.id] = folded
    assert folded.status is ZoneStatus.INACTIVE

    assert service.expand_to_ir_nodes(world.store_id, world.zone.id) == []


def test_비가동_에어컨은_대상에서_빠진다(world, service):
    """점검·철거 중인 에어컨(`AirconStatus.is_operable` 거짓)에는 IR 이 붙어 있어도 안 쏜다."""
    world.add_aircon(zone=world.zone, name="I3", status=AirconStatus.MAINTENANCE)
    _, operable = world.add_aircon(zone=world.zone, name="I4")

    targets = service.expand_to_ir_nodes(world.store_id, world.zone.id)

    assert [node.id for node in targets] == [operable[0].id]


def test_한_에어컨에_IR_행이_둘이면_둘_다_나온다(world, service):
    """`uq_nodes_active_aircon_type` 이 **부분** UNIQUE 라 죽은 IR 행이 남아 있을 수 있다.

    1:1 로 접으면 어느 행이 이기는지가 조용한 규칙이 된다 — 편 목록에 둘 다 실린다.
    """
    _, attached = world.add_aircon(zone=world.zone, name="I3", ir_nodes=2)

    targets = service.expand_to_ir_nodes(world.store_id, world.zone.id)

    assert [node.id for node in targets] == [attached[0].id, attached[1].id]
