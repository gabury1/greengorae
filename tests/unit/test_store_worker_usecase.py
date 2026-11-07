"""`StoreReportBatchUsecase` — 저장 워커가 큐 한 번에서 꺼낸 묶음을 차례대로 도메인 서비스에 넘긴다.

차례는 hub_status → whitelist → 보고 → ACK 이다. hub_status 는 `upsert_hubs` 한 번, whitelist 는
`upsert_hubs` 가 받아 준 허브마다 가장 늦게 받은 것 하나, 보고는 `process_reports` 한 번, ACK 는
하나씩 `process_ack` 이다.
"""

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from app.common.error import AppException, DeviceErrorCode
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
HUB_UNKNOWN = "9E:1F:00:00:0C:01"
HUB_IDS = {
    HUB_A: UUID("00000000-0000-0000-0000-00000000000a"),
    HUB_B: UUID("00000000-0000-0000-0000-00000000000b"),
}


class FakeDeviceAssignment:
    def __init__(self, calls: list, reject: set[str] = frozenset(), fail: Exception | None = None):
        self.calls = calls
        self.reject = reject
        self.fail = fail

    def upsert_hubs(self, hub_macs: list[str], *, now: datetime) -> dict:
        self.calls.append(("upsert_hubs", list(hub_macs), now))
        if self.fail is not None:
            raise self.fail
        return {mac: FakeHub(HUB_IDS[mac]) for mac in dict.fromkeys(hub_macs) if mac not in self.reject}


class FakeReportService:
    def __init__(self, calls: list, fail: Exception | None = None):
        self.calls = calls
        self.fail = fail

    def process_reports(self, reports: list[SensorReport], *, now: datetime) -> int:
        self.calls.append(("process_reports", [r.node_id for r in reports], now))
        if self.fail is not None:
            raise self.fail
        return len(reports) - 1 if reports else 0  # 하나는 값 규칙에 걸렸다고 치자


class FakeHub:
    def __init__(self, hub_id: UUID):
        self.id = hub_id


class FakeHubRepository:
    def __init__(self, calls: list, fail: Exception | None = None):
        self.calls = calls
        self.fail = fail

    def record_whitelist_report(self, *, hub_id: UUID, report: dict, observed_at: datetime) -> None:
        self.calls.append(("record_whitelist_report", hub_id, report, observed_at))
        if self.fail is not None:
            raise self.fail


class FakeCommandAckService:
    def __init__(self, calls: list, refuse: set[int] = frozenset(), fail: Exception | None = None):
        self.calls = calls
        self.refuse = refuse
        self.fail = fail

    def process_whitelist_report(self, hub_id: UUID, report: dict, *, now: datetime) -> None:
        self.calls.append(("process_whitelist_report", hub_id, report, now))

    def process_ack(self, hub_id: str, cmd_id: int, success: bool) -> None:
        self.calls.append(("process_ack", hub_id, cmd_id, success))
        if self.fail is not None:
            raise self.fail
        if cmd_id in self.refuse:
            raise AppException(DeviceErrorCode.COMMAND_NOT_FOUND)


def _report(hub: str, node: str) -> SensorReport:
    return SensorReport(hub_id=hub, node_id=node, node_type="SENSOR_NODE", temperature=24.0, timestamp=NOW)


def _usecase(
    calls: list,
    *,
    reject_hubs: set[str] = frozenset(),
    hub_status_fail: Exception | None = None,
    whitelist_fail: Exception | None = None,
    report_fail: Exception | None = None,
    ack_fail: Exception | None = None,
    refuse_acks: set[int] = frozenset(),
) -> StoreReportBatchUsecase:
    return StoreReportBatchUsecase(
        report_service=FakeReportService(calls, fail=report_fail),
        device_assignment=FakeDeviceAssignment(calls, reject=reject_hubs, fail=hub_status_fail),
        hub_repository=FakeHubRepository(calls, fail=whitelist_fail),
        command_ack_service=FakeCommandAckService(calls, refuse=refuse_acks, fail=ack_fail),
        clock=lambda: NOW,
    )


def test_the_four_kinds_go_in_order_hub_status_whitelist_reports_ack():
    calls: list = []
    batch = IngestBatch(
        hub_statuses=[HUB_A],
        whitelists=[WhitelistItem(hub_mac=HUB_A, report={"phase": "applied"}, received_at=NOW)],
        reports=[_report(HUB_A, "9E:1F:00:00:0A:02"), _report(HUB_A, "9E:1F:00:00:0A:03")],
        acks=[
            AckItem(hub_mac=HUB_A, cmd_id=7, success=True),
            AckItem(hub_mac=HUB_A, cmd_id=8, success=False),
        ],
    )

    result = _usecase(calls).execute(batch)

    assert calls == [
        ("upsert_hubs", [HUB_A], NOW),
        ("record_whitelist_report", HUB_IDS[HUB_A], {"phase": "applied"}, NOW),
        ("process_whitelist_report", HUB_IDS[HUB_A], {"phase": "applied"}, NOW),
        ("process_reports", ["9E:1F:00:00:0A:02", "9E:1F:00:00:0A:03"], NOW),
        ("process_ack", HUB_A, 7, True),
        ("process_ack", HUB_A, 8, False),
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

    result = _usecase(calls, reject_hubs={HUB_A}).execute(batch)

    assert calls[1][0] == "process_reports"
    assert result.rejected == 1


def test_empty_kinds_call_nothing():
    calls: list = []
    batch = IngestBatch(hub_statuses=[], whitelists=[], reports=[], acks=[])

    result = _usecase(calls).execute(batch)

    assert calls == []
    assert (result.reports, result.inserted, result.rejected) == (0, 0, 0)


def test_whitelist_keeps_only_the_latest_received_per_hub():
    """큐는 순서를 약속하지 않는다 — 통 안의 순서가 아니라 받은 시각으로 가장 늦은 것을 고른다."""
    calls: list = []
    later = NOW + timedelta(seconds=30)
    # 가장 늦은 것이 첫째도 끝도 아니게 둔다 — 「첫 것」 · 「끝 것」으로 골라도 테스트가 잡는다
    batch = IngestBatch(
        hub_statuses=[HUB_A, HUB_B],
        whitelists=[
            WhitelistItem(hub_mac=HUB_A, report={"phase": "middle"}, received_at=NOW + timedelta(seconds=10)),
            WhitelistItem(hub_mac=HUB_A, report={"phase": "late"}, received_at=later),
            WhitelistItem(hub_mac=HUB_B, report={"phase": "only"}, received_at=NOW),
            WhitelistItem(hub_mac=HUB_A, report={"phase": "early"}, received_at=NOW),
        ],
        reports=[],
        acks=[],
    )

    _usecase(calls).execute(batch)

    assert calls[1:] == [
        ("record_whitelist_report", HUB_IDS[HUB_A], {"phase": "late"}, later),
        ("process_whitelist_report", HUB_IDS[HUB_A], {"phase": "late"}, NOW),
        ("record_whitelist_report", HUB_IDS[HUB_B], {"phase": "only"}, NOW),
        ("process_whitelist_report", HUB_IDS[HUB_B], {"phase": "only"}, NOW),
    ]


def test_whitelist_is_stored_only_for_hubs_upsert_hubs_accepted():
    """대장이 거부한 허브(폐기 · 종류 다름 · 미등록)의 whitelist 는 저장하지 않는다. 옛 길도 쓰지 않는다."""
    calls: list = []
    batch = IngestBatch(
        hub_statuses=[HUB_A, HUB_B],
        whitelists=[
            WhitelistItem(hub_mac=HUB_A, report={"phase": "rejected-hub"}, received_at=NOW),
            WhitelistItem(hub_mac=HUB_B, report={"phase": "kept"}, received_at=NOW),
            # hub_status 없이 온 whitelist 는 받아 준 허브가 없으니 버린다
            WhitelistItem(hub_mac=HUB_UNKNOWN, report={"phase": "x"}, received_at=NOW),
        ],
        reports=[],
        acks=[],
    )

    _usecase(calls, reject_hubs={HUB_A}).execute(batch)

    assert [call for call in calls if call[0] == "record_whitelist_report"] == [
        ("record_whitelist_report", HUB_IDS[HUB_B], {"phase": "kept"}, NOW),
    ]


def test_an_ack_refused_by_the_domain_is_logged_and_the_rest_go_on(caplog):
    calls: list = []
    batch = IngestBatch(
        hub_statuses=[],
        whitelists=[],
        reports=[],
        acks=[
            AckItem(hub_mac=HUB_A, cmd_id=7, success=True),
            AckItem(hub_mac=HUB_A, cmd_id=8, success=True),
            AckItem(hub_mac=HUB_B, cmd_id=9, success=False),
        ],
    )

    with caplog.at_level(logging.WARNING):
        _usecase(calls, refuse_acks={8}).execute(batch)

    assert [call[2] for call in calls] == [7, 8, 9]
    rejected = [
        getattr(record, "_obs", {})
        for record in caplog.records
        if getattr(record, "_obs", {}).get("event") == "store_ack_rejected"
    ]
    assert len(rejected) == 1
    assert rejected[0]["payload"] == {"hub_id": HUB_A, "cmd_id": 8, "error_code": "COMMAND_NOT_FOUND"}


@pytest.mark.parametrize("where", ["hub_status", "whitelist", "reports", "ack"])
def test_db_failure_is_raised(where):
    calls: list = []
    batch = IngestBatch(
        hub_statuses=[HUB_A],
        whitelists=[WhitelistItem(hub_mac=HUB_A, report={"phase": "applied"}, received_at=NOW)],
        reports=[_report(HUB_A, "9E:1F:00:00:0A:02")],
        acks=[AckItem(hub_mac=HUB_A, cmd_id=7, success=True)],
    )
    error = ConnectionError("db down")
    if where == "hub_status":
        usecase = _usecase(calls, hub_status_fail=error)
    elif where == "whitelist":
        usecase = _usecase(calls, whitelist_fail=error)
    elif where == "reports":
        usecase = _usecase(calls, report_fail=error)
    else:
        usecase = _usecase(calls, ack_fail=error)

    with pytest.raises(ConnectionError):
        usecase.execute(batch)
