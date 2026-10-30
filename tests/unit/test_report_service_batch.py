"""`ReportService.process_reports` — 묶음 하나 · 트랜잭션 하나 · 리딩 한 문장.

대장 · 허브 · 노드는 `tests/conftest.py` 대역으로, 리딩은 받은 묶음을 적어 두는 대역으로 세운다.
판정이 단건과 같은지는 `test_device_assignment_many.py` 가 보고, 여기서는 묶음의 모양 ·
로그 · 실패를 본다.
"""

import logging
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy.exc import OperationalError

from app.core.domain.services.device.device_assignment_service import DeviceAssignmentService
from app.core.domain.services.device.registry_gate_service import RegistryGateService
from app.core.domain.services.device.report_service import ReportService
from app.core.ports.contracts.sensor_report import SensorReport
from tests.conftest import (
    FakeDeviceLedgerRepository,
    FakeDeviceRepository,
    FakeHubRepository,
    FakeNodeRepository,
    FakeUnitOfWork,
    make_aircon,
    make_device,
    make_hub,
    make_node,
)

NOW = datetime(2026, 10, 30, 3, 0, tzinfo=UTC)
HUB = "AA:BB:CC:DD:EE:00"
NODE = "AA:BB:CC:DD:EE:01"
STRANGER = "AA:BB:CC:DD:EE:09"


class RecordingTelemetry:
    def __init__(self, fail: Exception | None = None, duplicates: int = 0):
        self.batches: list[list] = []
        self.singles: list = []
        self.fail = fail
        # DB 가 이미 있는 (노드, 측정 시각)이라 버린 수 — 진짜 저장소의 `ON CONFLICT DO NOTHING`
        self.duplicates = duplicates

    def create_many(self, readings):
        if self.fail is not None:
            raise self.fail
        self.batches.append(list(readings))
        return len(readings) - self.duplicates

    def create(self, reading):
        self.singles.append(reading)
        return reading


class World:
    def __init__(self, telemetry: RecordingTelemetry | None = None):
        self.state = FakeDeviceRepository()
        self.ledger = FakeDeviceLedgerRepository()
        for mac, device_type in ((HUB, "HUB"), (NODE, "SENSOR_NODE")):
            self.ledger.devices[mac] = make_device(mac_address=mac, device_type=device_type)
        self.telemetry = telemetry or RecordingTelemetry()
        self.service = ReportService(
            telemetry_repository=self.telemetry,
            device_assignment=DeviceAssignmentService(
                hub_repository=FakeHubRepository(self.state),
                node_repository=FakeNodeRepository(self.state),
                registry_gate=RegistryGateService(self.ledger),
            ),
            aircon_repository=self.state,
            unit_of_work=FakeUnitOfWork(),
        )

    def place_in_zone(self, *, aircon_store=None):
        """허브를 매장에, 노드를 에어컨에 붙인다. 에어컨의 매장을 다르게 줄 수 있다."""
        store_id = uuid4()
        hub = make_hub(mac_address=HUB, store_id=store_id)
        self.state.hubs[hub.id] = hub
        self.state._hub_mac_index[HUB] = hub.id
        aircon = make_aircon(aircon_store or store_id, zone_id=uuid4())
        self.state.aircons[aircon.id] = aircon
        node = make_node(hub_id=hub.id, mac_address=NODE, node_type="SENSOR_NODE", aircon_id=aircon.id)
        self.state.nodes[node.id] = node
        return store_id, aircon


def _report(node: str = NODE, **fields) -> SensorReport:
    data = {"node_id": node, "node_type": "sensor", "temperature": 24.5, "humidity": 40.0, **fields}
    return SensorReport.from_mqtt_payload(HUB, data)


def _receipts(caplog) -> list[dict]:
    return [
        r._obs
        for r in caplog.records
        if getattr(r, "_obs", {}).get("event") in ("sensor_reading", "node_status")
    ]


def test_three_reports_of_one_node_are_one_pair_and_one_statement():
    world = World()

    inserted = world.service.process_reports([_report(), _report(), _report()], now=NOW)

    assert inserted == 3
    assert [len(batch) for batch in world.telemetry.batches] == [1 * 3]
    assert world.telemetry.singles == []
    assert len(world.state.nodes) == 1


def test_a_rejected_report_is_left_out_and_the_rest_is_stored(caplog):
    world = World()

    with caplog.at_level(logging.INFO):
        inserted = world.service.process_reports([_report(), _report(node=STRANGER)], now=NOW)

    assert inserted == 1
    events = [r._obs["event"] for r in caplog.records if hasattr(r, "_obs")]
    assert "device_announce_rejected" in events
    # 거부된 보고도 수신 로그는 남는다(단건과 같다 — 원본의 유일한 사본이다)
    assert len(_receipts(caplog)) == 2


def test_humidity_out_of_range_is_logged_and_left_out(caplog):
    world = World()

    with caplog.at_level(logging.INFO):
        inserted = world.service.process_reports([_report(humidity=140.0), _report()], now=NOW)

    assert inserted == 1
    events = [r._obs["event"] for r in caplog.records if hasattr(r, "_obs")]
    assert events.count("sensor_readings_save_failed") == 1


def test_a_database_error_is_raised_not_swallowed():
    world = World(RecordingTelemetry(fail=OperationalError("insert", {}, Exception("db down"))))

    with pytest.raises(OperationalError):
        world.service.process_reports([_report()], now=NOW)


def test_nothing_to_store_does_not_touch_the_database():
    world = World()

    assert world.service.process_reports([], now=NOW) == 0
    assert world.service.process_reports([_report(node=STRANGER)], now=NOW) == 0
    assert world.telemetry.batches == []


def test_each_receipt_log_carries_the_same_payload_as_the_single_path(caplog):
    single_world, batch_world = World(), World()
    store_id, aircon = single_world.place_in_zone()
    # 묶음 쪽도 같은 배치(같은 매장 · 같은 존)로 세운다
    batch_world.state.hubs.update(single_world.state.hubs)
    batch_world.state._hub_mac_index.update(single_world.state._hub_mac_index)
    batch_world.state.aircons.update(single_world.state.aircons)
    batch_world.state.nodes.update(single_world.state.nodes)
    report = _report(lux=120, seq=7)

    with caplog.at_level(logging.INFO):
        single_world.service.process_report(report)
        single = _receipts(caplog)
        caplog.clear()
        batch_world.service.process_reports([report], now=NOW)
        batch = _receipts(caplog)

    assert batch == single
    assert batch[0]["payload"]["zone_id"] == str(aircon.zone_id)
    assert batch[0]["payload"]["store_id"] == str(store_id)
    assert batch_world.telemetry.batches[0][0].zone_id == aircon.zone_id


def test_an_aircon_of_another_store_gives_no_zone():
    world = World()
    world.place_in_zone(aircon_store=uuid4())

    world.service.process_reports([_report()], now=NOW)

    assert world.telemetry.batches[0][0].zone_id is None


def test_readings_the_database_already_had_are_counted_in_a_log(caplog):
    world = World(RecordingTelemetry(duplicates=2))

    with caplog.at_level(logging.INFO):
        inserted = world.service.process_reports([_report(), _report(), _report()], now=NOW)

    assert inserted == 1
    dropped = [
        r._obs["payload"]
        for r in caplog.records
        if getattr(r, "_obs", {}).get("event") == "sensor_readings_duplicates_dropped"
    ]
    assert dropped == [{"handed": 3, "inserted": 1, "dropped": 2}]


def test_no_duplicate_log_when_every_reading_was_new(caplog):
    world = World()

    with caplog.at_level(logging.INFO):
        world.service.process_reports([_report()], now=NOW)

    events = [r._obs["event"] for r in caplog.records if hasattr(r, "_obs")]
    assert "sensor_readings_duplicates_dropped" not in events
