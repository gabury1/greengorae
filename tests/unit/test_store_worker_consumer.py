"""`SqsReportConsumer` — 큐에서 꺼내 원문을 가르고, usecase 가 끝난 뒤에만 지운다.

큐는 `tests/conftest.py:FakeMessageQueue` 로, usecase 는 받은 묶음을 적어 두는 Fake 로 세운다.
"""

import json
import logging
from datetime import UTC, datetime

from app.entrypoints.store_worker.store_report_batch_usecase import (
    IngestBatch,
    StoreBatchResult,
)
from app.core.ports.contracts.queue_message import ReportBatch, ReportItem
from app.entrypoints.store_worker.consumer import SqsReportConsumer
from tests.conftest import FakeMessageQueue

RECEIVED = datetime(2026, 10, 29, 1, 0, 0, 123456, tzinfo=UTC)
HUB = "9E:1F:00:00:0A:01"
NODE = "9E:1F:00:00:0A:02"


class FakeUsecase:
    def __init__(self, fail: Exception | None = None):
        self.batches: list[IngestBatch] = []
        self.fail = fail

    def execute(self, batch: IngestBatch) -> StoreBatchResult:
        self.batches.append(batch)
        if self.fail is not None:
            raise self.fail
        return StoreBatchResult(reports=len(batch.reports), rejected=0)


def _item(raw: dict | str, hub: str = HUB) -> ReportItem:
    body = raw if isinstance(raw, str) else json.dumps(raw)
    return ReportItem(hub_mac=hub, received_at=RECEIVED, raw=body)


def _report_raw(node: str = NODE.lower()) -> dict:
    return {"node_id": node, "node_type": "sensor", "temperature": 24.5, "humidity": 40.0}


def _queue_with(*batches: ReportBatch) -> FakeMessageQueue:
    queue = FakeMessageQueue(visibility_seconds=30.0, monotonic=lambda: 0.0)
    queue.enqueue([b.to_json() for b in batches])
    return queue


def _consumer(queue, usecase) -> SqsReportConsumer:
    return SqsReportConsumer(queue=queue, usecase=usecase, receive_max=10, wait_seconds=0)


def test_one_round_hands_the_batch_over_and_empties_the_queue():
    queue = _queue_with(ReportBatch(items=[_item(_report_raw())]))
    usecase = FakeUsecase()

    _consumer(queue, usecase).run_once()

    assert len(usecase.batches) == 1
    assert queue.entries == []


def test_three_kinds_are_split_like_the_old_subscriber():
    queue = _queue_with(
        ReportBatch(
            items=[
                _item(_report_raw()),
                _item({"type": "hub_status", "free_heap": 1000, "whitelist": {"phase": "applied"}}),
                _item({"type": "cmd_ack", "cmd_id": 7, "success": True}),
            ]
        )
    )
    usecase = FakeUsecase()

    _consumer(queue, usecase).run_once()

    batch = usecase.batches[0]
    assert batch.hub_statuses == [HUB]
    assert [(w.hub_mac, w.report, w.received_at) for w in batch.whitelists] == [
        (HUB, {"phase": "applied"}, RECEIVED)
    ]
    assert [(a.hub_mac, a.cmd_id, a.success) for a in batch.acks] == [(HUB, 7, True)]
    # 펌웨어는 node_id 를 소문자로 보낸다 — 값객체가 canonical MAC 으로 접는다(옛 구독기와 같은 결과)
    assert [(r.hub_id, r.node_id) for r in batch.reports] == [(HUB, NODE)]


def test_broken_raw_is_dropped_with_a_log_and_the_rest_goes_on(caplog):
    queue = _queue_with(
        ReportBatch(items=[_item("{not json"), _item({"node_id": NODE}), _item(_report_raw())])
    )
    usecase = FakeUsecase()

    with caplog.at_level(logging.ERROR):
        _consumer(queue, usecase).run_once()

    assert len(usecase.batches[0].reports) == 1
    events = [r._obs["event"] for r in caplog.records if hasattr(r, "_obs")]
    assert events.count("mqtt_message_error") == 2
    # 원문이 깨진 것은 다시 받아도 깨져 있다 — 통은 지운다
    assert queue.entries == []


def test_non_mac_identifiers_are_rejected_by_the_value_object(caplog):
    # MAC 의 정본은 값객체(`MacAddress`)다. `canonical_mac` 처럼 원본을 흘려보내지 않는다
    queue = _queue_with(
        ReportBatch(
            items=[
                _item(_report_raw(node="sensor-1")),
                _item({"type": "hub_status"}, hub="hub-1"),
                _item(_report_raw()),
            ]
        )
    )
    usecase = FakeUsecase()

    with caplog.at_level(logging.ERROR):
        _consumer(queue, usecase).run_once()

    batch = usecase.batches[0]
    assert [r.node_id for r in batch.reports] == [NODE]
    assert batch.hub_statuses == []
    events = [r._obs["event"] for r in caplog.records if hasattr(r, "_obs")]
    assert events.count("mqtt_message_error") == 2


def test_nothing_is_completed_when_the_usecase_raises():
    queue = _queue_with(ReportBatch(items=[_item(_report_raw())]))

    try:
        _consumer(queue, FakeUsecase(fail=ConnectionError("db down"))).run_once()
    except ConnectionError:
        pass

    assert len(queue.entries) == 1


def test_unreadable_envelope_stays_in_the_queue_and_the_others_are_completed():
    queue = FakeMessageQueue(visibility_seconds=30.0, monotonic=lambda: 0.0)
    queue.enqueue(['{"v": 2, "items": []}', ReportBatch(items=[_item(_report_raw())]).to_json()])
    usecase = FakeUsecase()

    _consumer(queue, usecase).run_once()

    assert [e.body for e in queue.entries] == ['{"v": 2, "items": []}']
    assert len(usecase.batches[0].reports) == 1


def test_empty_queue_does_not_call_the_usecase():
    usecase = FakeUsecase()

    _consumer(FakeMessageQueue(), usecase).run_once()

    assert usecase.batches == []
