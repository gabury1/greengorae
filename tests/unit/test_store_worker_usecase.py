"""`StoreReportBatchUsecase` — 저장 워커가 큐 한 번에서 꺼낸 묶음을 차례대로 도메인 서비스에 넘긴다.

hub_status 는 `upsert_hubs` 한 번, 보고는 `process_reports` 한 번이다. whitelist · ACK 는 묶음에
실려 오지만 아직 서비스를 부르지 않는다.
"""

from datetime import UTC, datetime

import pytest

from app.core.ports.contracts.sensor_report import SensorReport
from app.entrypoints.store_worker.store_report_batch_usecase import (
    AckItem,
    IngestBatch,
    StoreReportBatchUsecase,
    WhitelistItem,
)

NOW = datetime(2026, 10, 29, 1, 0, tzinfo=UTC)
HUB_A = "9E:1F:00:00:0A:01"
HUB_B = "9E:1F:00:00:0B:01"


class FakeDeviceAssignment:
    def __init__(self, calls: list, reject: set[str] = frozenset(), fail: Exception | None = None):
        self.calls = calls
        self.reject = reject
        self.fail = fail

    def upsert_hubs(self, hub_macs: list[str], *, now: datetime) -> dict:
        self.calls.append(("upsert_hubs", list(hub_macs), now))
        if self.fail is not None:
            raise self.fail
        return {mac: object() for mac in dict.fromkeys(hub_macs) if mac not in self.reject}


class FakeReportService:
    def __init__(self, calls: list, fail: Exception | None = None):
        self.calls = calls
        self.fail = fail

    def process_reports(self, reports: list[SensorReport], *, now: datetime) -> int:
        self.calls.append(("process_reports", [r.node_id for r in reports], now))
        if self.fail is not None:
            raise self.fail
        return len(reports) - 1 if reports else 0  # 하나는 값 규칙에 걸렸다고 치자


def _report(hub: str, node: str) -> SensorReport:
    return SensorReport(hub_id=hub, node_id=node, node_type="SENSOR_NODE", temperature=24.0, timestamp=NOW)


def _usecase(calls: list, *, report_fail: Exception | None = None, **assignment) -> StoreReportBatchUsecase:
    return StoreReportBatchUsecase(
        report_service=FakeReportService(calls, fail=report_fail),
        device_assignment=FakeDeviceAssignment(calls, **assignment),
        clock=lambda: NOW,
    )


def test_hub_status_goes_before_reports_and_each_is_one_call():
    calls: list = []
    batch = IngestBatch(
        hub_statuses=[HUB_A],
        whitelists=[],
        reports=[_report(HUB_A, "9E:1F:00:00:0A:02"), _report(HUB_A, "9E:1F:00:00:0A:03")],
        acks=[],
    )

    result = _usecase(calls).execute(batch)

    assert calls == [
        ("upsert_hubs", [HUB_A], NOW),
        ("process_reports", ["9E:1F:00:00:0A:02", "9E:1F:00:00:0A:03"], NOW),
    ]
    assert (result.reports, result.inserted, result.rejected) == (2, 1, 0)


def test_registry_rejected_hub_status_is_counted_once_and_reports_go_on():
    calls: list = []
    batch = IngestBatch(
        hub_statuses=[HUB_A, HUB_B, HUB_A],
        whitelists=[],
        reports=[_report(HUB_B, "9E:1F:00:00:0B:02")],
        acks=[],
    )

    result = _usecase(calls, reject={HUB_A}).execute(batch)

    assert calls[1][0] == "process_reports"
    assert result.rejected == 1


def test_empty_kinds_call_nothing():
    calls: list = []
    batch = IngestBatch(
        hub_statuses=[],
        whitelists=[WhitelistItem(hub_mac=HUB_A, report={"phase": "applied"}, received_at=NOW)],
        reports=[],
        acks=[AckItem(hub_mac=HUB_A, cmd_id=7, success=True)],
    )

    result = _usecase(calls).execute(batch)

    # whitelist · ACK 는 아직 서비스를 안 부르고, 빈 갈래는 DB 에 가지 않는다
    assert calls == []
    assert (result.reports, result.inserted, result.rejected) == (0, 0, 0)


@pytest.mark.parametrize("where", ["hub_status", "reports"])
def test_db_failure_is_raised(where):
    calls: list = []
    batch = IngestBatch(
        hub_statuses=[HUB_A], whitelists=[], reports=[_report(HUB_A, "9E:1F:00:00:0A:02")], acks=[]
    )
    error = ConnectionError("db down")
    usecase = _usecase(calls, fail=error) if where == "hub_status" else _usecase(calls, report_fail=error)

    with pytest.raises(ConnectionError):
        usecase.execute(batch)
