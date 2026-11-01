"""`ReportParser` — 큐에서 꺼낸 원문을 종류별로 갈라 usecase 가 받는 묶음으로 만든다."""

import json
import logging
from datetime import UTC, datetime

from app.core.ports.contracts.queue_message import ReportItem
from app.entrypoints.store_worker.report_parser import ReportParser

RECEIVED = datetime(2026, 10, 29, 1, 0, 0, 123456, tzinfo=UTC)
HUB = "9E:1F:00:00:0A:01"
NODE = "9E:1F:00:00:0A:02"


def _item(raw: dict | str, hub: str = HUB) -> ReportItem:
    body = raw if isinstance(raw, str) else json.dumps(raw)
    return ReportItem(hub_mac=hub, received_at=RECEIVED, raw=body)


def _report_raw(node: str = NODE.lower()) -> dict:
    return {"node_id": node, "node_type": "sensor", "temperature": 24.5, "humidity": 40.0}


def _events(caplog) -> list[str]:
    return [r._obs["event"] for r in caplog.records if hasattr(r, "_obs")]


def test_three_kinds_are_split_like_the_old_subscriber():
    batch = ReportParser().parse(
        [
            _item(_report_raw()),
            _item({"type": "hub_status", "free_heap": 1000, "whitelist": {"phase": "applied"}}),
            _item({"type": "cmd_ack", "cmd_id": 7, "success": True}),
        ]
    )

    assert batch.hub_statuses == [HUB]
    assert [(w.hub_mac, w.report, w.received_at) for w in batch.whitelists] == [
        (HUB, {"phase": "applied"}, RECEIVED)
    ]
    assert [(a.hub_mac, a.cmd_id, a.success) for a in batch.acks] == [(HUB, 7, True)]
    # 펌웨어는 node_id 를 소문자로 보낸다 — 값객체가 canonical MAC 으로 접는다(옛 구독기와 같은 결과)
    assert [(r.hub_id, r.node_id) for r in batch.reports] == [(HUB, NODE)]


def test_the_time_the_receiver_got_the_report_becomes_its_measured_time():
    batch = ReportParser().parse([_item(_report_raw())])

    assert batch.reports[0].timestamp == RECEIVED


def test_hub_status_without_whitelist_adds_only_the_hub():
    batch = ReportParser().parse([_item({"type": "hub_status"})])

    assert batch.hub_statuses == [HUB]
    assert batch.whitelists == []


def test_whitelist_that_is_not_an_object_is_logged_and_left_out(caplog):
    with caplog.at_level(logging.INFO):
        batch = ReportParser().parse([_item({"type": "hub_status", "whitelist": [1, 2]})])

    assert batch.hub_statuses == [HUB]
    assert batch.whitelists == []
    assert _events(caplog) == ["hub_status_received", "hub_whitelist_report_invalid"]


def test_broken_raw_is_dropped_with_a_log_and_the_rest_goes_on(caplog):
    with caplog.at_level(logging.ERROR):
        batch = ReportParser().parse([_item("{not json"), _item({"node_id": NODE}), _item(_report_raw())])

    assert len(batch.reports) == 1
    assert _events(caplog).count("mqtt_message_error") == 2


def test_cmd_ack_whose_cmd_id_is_not_a_command_number_is_dropped_with_a_log(caplog):
    """명령 번호는 0~65535 정수다(없으면 0). 그 밖의 값은 DB 까지 가기 전에 여기서 버린다."""
    bad = ["7", 7.0, True, {}, [7], None, -1, 65536]
    good = [{"type": "cmd_ack", "cmd_id": 7, "success": True}, {"type": "cmd_ack", "success": True}]
    raws = [{"type": "cmd_ack", "cmd_id": value, "success": True} for value in bad] + good

    with caplog.at_level(logging.ERROR):
        batch = ReportParser().parse([_item(raw) for raw in raws])

    assert [ack.cmd_id for ack in batch.acks] == [7, 0]
    assert _events(caplog).count("mqtt_message_error") == len(bad)


def test_non_mac_identifiers_are_rejected_by_the_value_object(caplog):
    # MAC 의 정본은 값객체(`MacAddress`)다. `canonical_mac` 처럼 원본을 흘려보내지 않는다
    with caplog.at_level(logging.ERROR):
        batch = ReportParser().parse(
            [
                _item(_report_raw(node="sensor-1")),
                _item({"type": "hub_status"}, hub="hub-1"),
                _item(_report_raw()),
            ]
        )

    assert [r.node_id for r in batch.reports] == [NODE]
    assert batch.hub_statuses == []
    assert _events(caplog).count("mqtt_message_error") == 2


def test_error_log_names_the_branch_it_failed_in(caplog):
    with caplog.at_level(logging.ERROR):
        ReportParser().parse([_item({"type": "cmd_ack", "success": True}, hub="hub-1")])

    errors = [
        r._obs["payload"]
        for r in caplog.records
        if getattr(r, "_obs", {}).get("event") == "mqtt_message_error"
    ]
    # 허브 MAC 이 먼저 깨지면 갈래를 알기 전이라 기본값 on_report 다(옛 구독기와 같다)
    assert errors == [
        {"topic": None, "hub_id": None, "callback": "on_report", "error_type": "ValidationError"}
    ]
