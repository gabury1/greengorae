"""`StoreReportBatchUsecase` — 저장 워커가 큐 한 번에서 꺼낸 묶음을 차례대로 도메인 서비스에 넘긴다.

뼈대 걸음이라 저장은 지금 있는 단건 메서드(`upsert_hub` · `process_report`)를 그대로 부른다.
whitelist · ACK 는 묶음에 실려 오지만 아직 서비스를 부르지 않는다.
"""

from datetime import UTC, datetime

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.entrypoints.store_worker.store_report_batch_usecase import (
    AckItem,
    IngestBatch,
    StoreReportBatchUsecase,
    WhitelistItem,
)
from app.core.ports.contracts.sensor_report import SensorReport

NOW = datetime(2026, 10, 29, 1, 0, tzinfo=UTC)
HUB_A = "9E:1F:00:00:0A:01"
HUB_B = "9E:1F:00:00:0B:01"


class FakeDeviceAssignment:
    def __init__(self, calls: list, reject: set[str] = frozenset(), fail: Exception | None = None):
        self.calls = calls
        self.reject = reject
        self.fail = fail

    def upsert_hub(self, mac_address: str, *, now: datetime):
        self.calls.append(("upsert_hub", mac_address, now))
        if self.fail is not None:
            raise self.fail
        if mac_address in self.reject:
            raise AppException(DeviceErrorCode.DEVICE_NOT_REGISTERED)


class FakeReportService:
    def __init__(self, calls: list):
        self.calls = calls

    def process_report(self, report: SensorReport):
        self.calls.append(("process_report", report.node_id))


def _report(hub: str, node: str) -> SensorReport:
    return SensorReport(hub_id=hub, node_id=node, node_type="SENSOR_NODE", temperature=24.0, timestamp=NOW)


def _usecase(calls: list, **assignment) -> StoreReportBatchUsecase:
    return StoreReportBatchUsecase(
        report_service=FakeReportService(calls),
        device_assignment=FakeDeviceAssignment(calls, **assignment),
        clock=lambda: NOW,
    )


def test_hub_status_goes_before_reports():
    calls: list = []
    batch = IngestBatch(
        hub_statuses=[HUB_A],
        whitelists=[],
        reports=[_report(HUB_A, "9E:1F:00:00:0A:02"), _report(HUB_A, "9E:1F:00:00:0A:03")],
        acks=[],
    )

    result = _usecase(calls).execute(batch)

    assert calls == [
        ("upsert_hub", HUB_A, NOW),
        ("process_report", "9E:1F:00:00:0A:02"),
        ("process_report", "9E:1F:00:00:0A:03"),
    ]
    assert result.reports == 2
    assert result.rejected == 0


def test_same_hub_status_twice_in_a_batch_upserts_once():
    calls: list = []
    batch = IngestBatch(hub_statuses=[HUB_A, HUB_B, HUB_A], whitelists=[], reports=[], acks=[])

    _usecase(calls).execute(batch)

    assert [c[1] for c in calls] == [HUB_A, HUB_B]


def test_registry_rejected_hub_status_does_not_stop_reports():
    calls: list = []
    batch = IngestBatch(
        hub_statuses=[HUB_A, HUB_B],
        whitelists=[],
        reports=[_report(HUB_B, "9E:1F:00:00:0B:02")],
        acks=[],
    )

    result = _usecase(calls, reject={HUB_A}).execute(batch)

    assert ("process_report", "9E:1F:00:00:0B:02") in calls
    assert result.rejected == 1


def test_whitelist_and_ack_call_no_service_yet():
    calls: list = []
    batch = IngestBatch(
        hub_statuses=[],
        whitelists=[WhitelistItem(hub_mac=HUB_A, report={"phase": "applied"}, received_at=NOW)],
        reports=[],
        acks=[AckItem(hub_mac=HUB_A, cmd_id=7, success=True)],
    )

    _usecase(calls).execute(batch)

    assert calls == []


def test_db_failure_on_hub_status_is_raised():
    # 큐에서 지우지 않게 하려면 DB 오류가 여기서 삼켜지면 안 된다.
    calls: list = []
    batch = IngestBatch(hub_statuses=[HUB_A], whitelists=[], reports=[], acks=[])

    with pytest.raises(ConnectionError):
        _usecase(calls, fail=ConnectionError("db down")).execute(batch)
