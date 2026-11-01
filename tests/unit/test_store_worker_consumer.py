"""`SqsReportConsumer` — 큐에서 꺼내 원문을 가르고, usecase 가 끝난 뒤에만 지운다.

종류별로 가르는 판정은 `test_store_worker_report_parser.py` 가 본다.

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
        return StoreBatchResult(reports=len(batch.reports), rejected=0, inserted=len(batch.reports))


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
    return SqsReportConsumer(queue=queue, usecase=usecase, receive_max=10, wait_seconds=0, probe=lambda: None)


def test_one_round_hands_the_batch_over_and_empties_the_queue():
    queue = _queue_with(ReportBatch(items=[_item(_report_raw())]))
    usecase = FakeUsecase()

    _consumer(queue, usecase).run_once()

    assert len(usecase.batches) == 1
    assert queue.entries == []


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


# --- 묶음이 실패했을 때(W3) -------------------------------------------------------------

from sqlalchemy.exc import IntegrityError, OperationalError  # noqa: E402

from app.entrypoints.store_worker.consumer import DatabaseUnavailable  # noqa: E402


def _db_down() -> OperationalError:
    return OperationalError("select 1", {}, Exception("connection refused"))


def _bad_row() -> IntegrityError:
    return IntegrityError("insert", {}, Exception("fk_sensor_readings_zone_id_zones"))


class ScriptedUsecase:
    """부를 때마다 판정 함수로 실패를 정한다. 받은 묶음은 적어 둔다."""

    def __init__(self, judge):
        self.batches: list[IngestBatch] = []
        self.judge = judge

    def execute(self, batch: IngestBatch) -> StoreBatchResult:
        self.batches.append(batch)
        error = self.judge(batch, len(self.batches))
        if error is not None:
            raise error
        return StoreBatchResult(reports=len(batch.reports), rejected=0, inserted=len(batch.reports))


def _three_reports_queue() -> FakeMessageQueue:
    nodes = ["9e:1f:00:00:0a:02", "9e:1f:00:00:0a:03", "9e:1f:00:00:0a:04"]
    return _queue_with(ReportBatch(items=[_item(_report_raw(node=n)) for n in nodes]))


def test_database_unavailable_keeps_every_message_and_says_so():
    queue = _three_reports_queue()
    usecase = ScriptedUsecase(lambda batch, n: _db_down())

    try:
        _consumer(queue, usecase).run_once()
        raised = None
    except DatabaseUnavailable as exc:
        raised = exc

    assert raised is not None
    assert len(queue.entries) == 1
    # 한 건씩 다시 넣지 않는다 — DB 가 없으면 다시 넣어도 같다
    assert len(usecase.batches) == 1


def test_bad_row_retries_one_by_one_drops_only_it_and_completes(caplog):
    queue = _three_reports_queue()
    bad_node = "9E:1F:00:00:0A:03"

    def judge(batch, n):
        if n == 1:
            return _bad_row()
        return _bad_row() if [r.node_id for r in batch.reports] == [bad_node] else None

    usecase = ScriptedUsecase(judge)

    with caplog.at_level(logging.ERROR):
        _consumer(queue, usecase).run_once()

    singles = [[r.node_id for r in b.reports] for b in usecase.batches[1:]]
    assert singles == [["9E:1F:00:00:0A:02"], [bad_node], ["9E:1F:00:00:0A:04"]]
    assert queue.entries == []
    rejected = [
        r._obs for r in caplog.records if getattr(r, "_obs", {}).get("event") == "store_batch_row_rejected"
    ]
    assert len(rejected) == 1
    assert rejected[0]["payload"]["dropped"] == 1
    assert rejected[0]["payload"]["error_type"] == "IntegrityError"


def test_a_bad_ack_is_dropped_alone_and_the_acks_after_it_go_on(caplog):
    """한 건씩 다시 넣을 때 ACK 도 하나씩 간다. 하나가 데이터 오류를 내도 그 뒤 ACK 는 처리된다."""
    queue = _queue_with(
        ReportBatch(items=[_item({"type": "cmd_ack", "cmd_id": n, "success": True}) for n in (7, 8, 9)])
    )

    def judge(batch, n):
        if n == 1:
            return _bad_row()
        return _bad_row() if [ack.cmd_id for ack in batch.acks] == [8] else None

    usecase = ScriptedUsecase(judge)

    with caplog.at_level(logging.ERROR):
        _consumer(queue, usecase).run_once()

    assert [[ack.cmd_id for ack in b.acks] for b in usecase.batches[1:]] == [[7], [8], [9]]
    assert queue.entries == []
    rejected = [
        r._obs for r in caplog.records if getattr(r, "_obs", {}).get("event") == "store_batch_row_rejected"
    ]
    assert rejected[0]["payload"]["dropped"] == 1
    assert rejected[0]["payload"]["acks"] == 3


def test_retrying_one_by_one_keeps_each_whitelist_with_its_hub_status():
    """whitelist 는 `upsert_hubs` 가 받아 준 허브만 저장하므로, 다시 넣을 때도 제 허브의 hub_status 와 함께 간다."""
    hub_b = "9E:1F:00:00:0B:01"
    queue = _queue_with(
        ReportBatch(
            items=[
                _item({"type": "hub_status", "whitelist": {"phase": "a"}}),
                _item({"type": "hub_status", "whitelist": {"phase": "b"}}, hub=hub_b),
                _item(_report_raw()),
            ]
        )
    )
    usecase = ScriptedUsecase(lambda batch, n: _bad_row() if n == 1 else None)

    _consumer(queue, usecase).run_once()

    retried = [
        (b.hub_statuses, [w.report["phase"] for w in b.whitelists])
        for b in usecase.batches[1:]
        if b.whitelists
    ]
    assert retried == [([HUB], ["a"]), ([hub_b], ["b"])]


def test_database_going_down_while_retrying_one_by_one_keeps_the_messages():
    queue = _three_reports_queue()
    usecase = ScriptedUsecase(lambda batch, n: _bad_row() if n == 1 else _db_down())

    try:
        _consumer(queue, usecase).run_once()
    except DatabaseUnavailable:
        pass

    assert len(queue.entries) == 1


def test_database_ready_asks_the_probe():
    def down():
        raise _db_down()

    consumer = _consumer(FakeMessageQueue(), FakeUsecase())
    consumer.probe = down
    assert consumer.database_ready() is False
    consumer.probe = lambda: None
    assert consumer.database_ready() is True
