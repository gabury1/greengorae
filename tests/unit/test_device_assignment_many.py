"""`DeviceAssignmentService.upsert_many` · `upsert_hubs` — 단건과 판정이 같은가.

같은 판정 표를 단건(`upsert_hub_and_node` · `upsert_hub`)과 묶음에 한 번씩 돌려, 결과 ·
남는 행 · 남는 로그 이벤트가 같은지 본다. 대역은 경우마다 새로 세운다(`tests/conftest.py`).
"""

import logging
from datetime import UTC, datetime

import pytest

from app.common.error import AppException
from app.core.domain.services.device.device_assignment_service import DeviceAssignmentService, ReportedPair
from app.core.domain.services.device.registry_gate_service import RegistryGateService
from tests.conftest import (
    FakeDeviceLedgerRepository,
    FakeDeviceRepository,
    FakeHubRepository,
    FakeNodeRepository,
    make_device,
    make_hub,
    make_node,
)

NOW = datetime(2026, 10, 30, tzinfo=UTC)
HUB = "AA:BB:CC:DD:EE:00"
OTHER_HUB = "AA:BB:CC:DD:EE:99"
NODE = "AA:BB:CC:DD:EE:01"


class World:
    """대역 한 벌 — 경우마다 새로 세워 단건과 묶음이 서로의 상태를 안 본다."""

    def __init__(self):
        self.state = FakeDeviceRepository()
        self.ledger = FakeDeviceLedgerRepository()
        self.service = DeviceAssignmentService(
            hub_repository=FakeHubRepository(self.state),
            node_repository=FakeNodeRepository(self.state),
            registry_gate=RegistryGateService(self.ledger),
        )

    def register(self, mac: str, device_type: str, **overrides) -> None:
        self.ledger.devices[mac] = make_device(mac_address=mac, device_type=device_type, **overrides)

    def place_hub(self, mac: str):
        hub = make_hub(mac_address=mac)
        self.state.hubs[hub.id] = hub
        self.state._hub_mac_index[mac] = hub.id
        return hub

    def snapshot(self) -> tuple:
        hubs = {hub.id: hub.mac_address for hub in self.state.hubs.values()}
        nodes = sorted((node.mac_address, hubs.get(node.hub_id)) for node in self.state.nodes.values())
        return sorted(hubs.values()), nodes


def _hub_ok(world):
    world.register(HUB, "HUB")


def _both_ok(world):
    world.register(HUB, "HUB")
    world.register(NODE, "SENSOR_NODE")


def _hub_retired(world):
    world.register(HUB, "HUB", retired_at=NOW)
    world.register(NODE, "SENSOR_NODE")


def _hub_retired_node_retired(world):
    world.register(HUB, "HUB", retired_at=NOW)
    world.register(NODE, "SENSOR_NODE", retired_at=NOW)


def _hub_type_mismatch(world):
    world.register(HUB, "SENSOR_NODE")
    world.register(NODE, "SENSOR_NODE")


def _node_unregistered(world):
    _hub_ok(world)


def _node_retired(world):
    world.register(HUB, "HUB")
    world.register(NODE, "SENSOR_NODE", retired_at=NOW)


def _node_type_mismatch(world):
    world.register(HUB, "HUB")
    world.register(NODE, "IR_NODE")


def _node_owned_by_other_hub(world):
    _both_ok(world)
    other = world.place_hub(OTHER_HUB)
    node = make_node(hub_id=other.id, mac_address=NODE, node_type="SENSOR_NODE")
    world.state.nodes[node.id] = node


def _node_already_here(world):
    _both_ok(world)
    hub = world.place_hub(HUB)
    node = make_node(hub_id=hub.id, mac_address=NODE, node_type="SENSOR_NODE")
    world.state.nodes[node.id] = node


def _node_unassigned(world):
    _both_ok(world)
    node = make_node(hub_id=None, mac_address=NODE, node_type="SENSOR_NODE")
    world.state.nodes[node.id] = node


# (이름, 대역 준비, 보고의 node_type, 단건이 통과시키나). node_type 은 `SensorReport` 가 펌웨어 소문자를
# 접은 값이다. 통과 칸은 표가 「전부 거부」로 비어 버리는 것을 막는다 — 비면 비교가 늘 같다.
CASES = [
    ("둘 다 대장에 있음", _both_ok, "SENSOR_NODE", True),
    ("허브 대장 없음", lambda world: world.register(NODE, "SENSOR_NODE"), "SENSOR_NODE", False),
    ("허브 폐기", _hub_retired, "SENSOR_NODE", False),
    ("허브 종류 다름", _hub_type_mismatch, "SENSOR_NODE", False),
    # 허브가 거부되면 단건은 노드를 대장에 묻지 않는다 — 노드도 거부될 물건이어도 로그는 허브 한 줄이다
    ("허브 · 노드 둘 다 대장 없음", lambda world: None, "SENSOR_NODE", False),
    ("허브 · 노드 둘 다 폐기", _hub_retired_node_retired, "SENSOR_NODE", False),
    ("노드 대장 없음", _node_unregistered, "SENSOR_NODE", False),
    ("노드 폐기", _node_retired, "SENSOR_NODE", False),
    ("노드 종류 다름", _node_type_mismatch, "SENSOR_NODE", False),
    ("잘못된 node_type", _both_ok, "toaster", False),
    ("다른 허브 소속", _node_owned_by_other_hub, "SENSOR_NODE", False),
    ("무소속", _node_unassigned, "SENSOR_NODE", False),
    ("이미 이 허브 소속", lambda world: _node_already_here(world), "SENSOR_NODE", True),
]


def _events(caplog) -> list[str]:
    return [r._obs["event"] for r in caplog.records if hasattr(r, "_obs")]


def _single(prepare, node_type, caplog):
    world = World()
    prepare(world)
    caplog.clear()
    try:
        hub, node = world.service.upsert_hub_and_node(HUB, NODE, node_type, now=NOW)
        outcome = (hub.mac_address, node.mac_address)
    except (AppException, ValueError):
        outcome = None
    return outcome, world.snapshot(), _events(caplog)


def _batch(prepare, node_type, caplog):
    world = World()
    prepare(world)
    caplog.clear()
    pair = ReportedPair(HUB, NODE, node_type)
    result = world.service.upsert_many([pair], now=NOW)[pair]
    outcome = None if result is None else (result[0].mac_address, result[1].mac_address)
    return outcome, world.snapshot(), _events(caplog)


@pytest.mark.parametrize(("name", "prepare", "node_type", "passes"), CASES, ids=[c[0] for c in CASES])
def test_batch_judges_each_pair_like_the_single_call(name, prepare, node_type, passes, caplog):
    with caplog.at_level(logging.INFO):
        single = _single(prepare, node_type, caplog)
        batch = _batch(prepare, node_type, caplog)

    assert (single[0] is not None) == passes
    assert batch == single


@pytest.mark.parametrize(
    ("name", "prepare"),
    [("허브 대장에 있음", _hub_ok), ("허브 대장 없음", lambda world: None), ("허브 폐기", _hub_retired)],
    ids=["ok", "unregistered", "retired"],
)
def test_upsert_hubs_judges_like_upsert_hub(name, prepare, caplog):
    with caplog.at_level(logging.INFO):
        single_world = World()
        prepare(single_world)
        caplog.clear()
        try:
            single = single_world.service.upsert_hub(HUB, now=NOW).mac_address
        except AppException:
            single = None
        single_events = _events(caplog)

        batch_world = World()
        prepare(batch_world)
        caplog.clear()
        batch = batch_world.service.upsert_hubs([HUB, HUB], now=NOW).get(HUB)
        batch_mac = batch.mac_address if batch is not None else None
        batch_events = _events(caplog)

    assert batch_mac == single
    assert batch_world.snapshot() == single_world.snapshot()
    # 같은 허브가 묶음에 두 번 와도 한 번만 잰다
    assert batch_events == single_events


def test_a_batch_of_many_pairs_matches_calling_the_single_path_in_order(caplog):
    """보고 여럿 — 같은 노드 반복 · 노드가 허브를 옮김 · 거부가 섞여도 차례대로 부른 것과 같다."""
    hub_b = "AA:BB:CC:DD:EE:02"
    node_2 = "AA:BB:CC:DD:EE:03"
    stranger = "AA:BB:CC:DD:EE:04"
    pairs = [
        ReportedPair(HUB, NODE, "SENSOR_NODE"),
        ReportedPair(HUB, NODE, "SENSOR_NODE"),
        ReportedPair(hub_b, NODE, "SENSOR_NODE"),  # 이미 HUB 에 붙었으니 소속 어긋남
        ReportedPair(hub_b, node_2, "SENSOR_NODE"),
        ReportedPair(HUB, stranger, "SENSOR_NODE"),  # 대장에 없음
    ]

    def prepare(world):
        for mac in (HUB, hub_b):
            world.register(mac, "HUB")
        for mac in (NODE, node_2):
            world.register(mac, "SENSOR_NODE")
        # node_2 는 이미 hub_b 의 것 — 다시 알려도 그대로
        owner = world.place_hub(hub_b)
        node = make_node(hub_id=owner.id, mac_address=node_2, node_type="SENSOR_NODE")
        world.state.nodes[node.id] = node

    single_world = World()
    prepare(single_world)
    caplog.set_level(logging.INFO)
    caplog.clear()
    single = {}
    for pair in pairs:
        try:
            hub, node = single_world.service.upsert_hub_and_node(
                pair.hub_mac, pair.node_mac, pair.node_type, now=NOW
            )
            single[pair] = (hub.mac_address, node.mac_address)
        except (AppException, ValueError):
            single.setdefault(pair, None)

    single_events = _events(caplog)

    batch_world = World()
    prepare(batch_world)
    caplog.clear()
    results = batch_world.service.upsert_many(pairs, now=NOW)
    batch = {pair: None if r is None else (r[0].mac_address, r[1].mac_address) for pair, r in results.items()}
    batch_events = _events(caplog)

    assert batch == single
    assert batch_world.snapshot() == single_world.snapshot()
    # 남는 로그도 같다. 묶음은 대장 거부를 먼저 한꺼번에 남기므로 차례만 다르다
    assert sorted(batch_events) == sorted(single_events)
    assert "node_report_hub_mismatch" in batch_events


def test_a_node_moving_between_hubs_in_one_batch_is_tried_again_with_the_next_hub():
    """앞 허브로는 소속이 안 맞고 뒤 허브가 주인이면, 단건 차례처럼 뒤 쌍이 붙는다."""
    world = World()
    world.register(HUB, "HUB")
    world.register(OTHER_HUB, "HUB")
    world.register(NODE, "SENSOR_NODE")
    owner = world.place_hub(OTHER_HUB)
    node = make_node(hub_id=owner.id, mac_address=NODE, node_type="SENSOR_NODE")
    world.state.nodes[node.id] = node
    first, second = ReportedPair(HUB, NODE, "SENSOR_NODE"), ReportedPair(OTHER_HUB, NODE, "SENSOR_NODE")

    results = world.service.upsert_many([first, second], now=NOW)

    assert results[first] is None
    assert results[second] is not None and results[second][0].mac_address == OTHER_HUB
