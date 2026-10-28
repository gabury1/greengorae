"""`ReportBatch` — 수신이 SQS 한 통에 싣는 모양. 수신과 저장 워커가 같은 코드를 쓴다."""

from datetime import UTC, datetime

import pytest

from app.core.ports.contracts.queue_message import QueueMessage, ReportBatch, ReportItem

RAW = '{"type":"hub_status","wifi_rssi":-61}'


def _item(mac: str = "AA:BB:CC:DD:EE:FF", raw: str = RAW) -> ReportItem:
    return ReportItem(hub_mac=mac, received_at=datetime(2026, 10, 28, 10, 55, 0, 123000, tzinfo=UTC), raw=raw)


def test_json_round_trip_keeps_items_in_order_and_raw_untouched():
    batch = ReportBatch(items=[_item("AA:BB:CC:DD:EE:01"), _item("AA:BB:CC:DD:EE:02", raw="not even json")])

    again = ReportBatch.from_json(batch.to_json())

    assert again == batch
    assert [i.hub_mac for i in again.items] == ["AA:BB:CC:DD:EE:01", "AA:BB:CC:DD:EE:02"]
    assert again.items[1].raw == "not even json"


def test_wire_shape_is_versioned_and_received_at_is_iso_utc():
    text = ReportBatch(items=[_item()]).to_json()

    assert '"v":1' in text
    assert '"received_at":"2026-10-28T10:55:00.123000Z"' in text
    assert '"hub_mac":"AA:BB:CC:DD:EE:FF"' in text


def test_unknown_version_is_rejected():
    with pytest.raises(ValueError):
        ReportBatch.from_json('{"v":2,"items":[]}')


def test_queue_message_is_frozen():
    message = QueueMessage(body="x", handle="h", received_count=1)

    with pytest.raises(Exception):
        message.body = "y"  # type: ignore[misc]
