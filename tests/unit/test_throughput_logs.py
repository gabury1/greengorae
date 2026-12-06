"""처리량 로그 — 수신 flush 마다 `receiver_batch_flushed`, 저장 워커 바퀴마다 `store_batch_stored`.

Loki 에서 LogQL unwrap 으로 합계 · 분위수를 뽑으므로 숫자는 숫자 필드여야 한다.
"""

import logging
import time
from datetime import UTC, datetime

from app.core.adapters.outbound.queue.sqs_message_queue import SqsMessageQueue
from app.core.ports.contracts.queue_message import QueueMessage, ReportBatch, ReportItem
from app.entrypoints.receiver.forwarder import ReportBatchForwarder
from app.entrypoints.store_worker.consumer import SqsReportConsumer
from app.entrypoints.store_worker.store_report_batch_usecase import StoreBatchResult
from tests.conftest import FakeMessageQueue
from tests.unit.test_sqs_message_queue import QUEUE_URL, _FakeSqsClient

HUB = "9E:1F:00:00:0A:01"
RAW = '{"node_id":"9e:1f:00:00:0a:02","node_type":"sensor","temperature":24.5,"humidity":40.0}'


def _item() -> ReportItem:
    return ReportItem(hub_mac=HUB, received_at=datetime(2026, 12, 5, tzinfo=UTC), raw=RAW)


def _events(caplog, name: str) -> list[dict]:
    return [r._obs for r in caplog.records if hasattr(r, "_obs") and r._obs["event"] == name]


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_forwarder_logs_one_line_per_flush_with_numeric_fields(caplog):
    clock = _Clock()
    queue = FakeMessageQueue()
    forwarder = ReportBatchForwarder(queue, monotonic=clock, sleep=lambda _s: None)
    forwarder.add(_item(), 1)
    forwarder.add(_item(), 2)
    clock.now += 0.3

    with caplog.at_level(logging.INFO):
        forwarder.flush()

    (obs,) = _events(caplog, "receiver_batch_flushed")
    payload = obs["payload"]
    assert obs["log_group"] == "system"
    assert payload["items"] == 2
    assert payload["queue_messages"] == 1
    assert payload["bytes"] == len(queue.entries[0].body.encode())
    assert 299 <= payload["buffer_wait_ms"] <= 301
    assert payload["enqueue_ms"] >= 0
    assert payload["retries"] == 0
    assert all(isinstance(v, int | float) for v in payload.values())


def test_forwarder_counts_retries_in_the_line(caplog):
    class FlakyQueue(FakeMessageQueue):
        calls = 0

        def enqueue(self, bodies):
            self.calls += 1
            return [0] if self.calls == 1 else super().enqueue(bodies)

    forwarder = ReportBatchForwarder(FlakyQueue(), retry_delays=(0.0, 0.0), sleep=lambda _s: None)
    forwarder.add(_item(), 1)

    with caplog.at_level(logging.INFO):
        forwarder.flush()

    (obs,) = _events(caplog, "receiver_batch_flushed")
    assert obs["payload"]["retries"] == 1


def test_forwarder_is_silent_when_switched_off_or_buffer_empty(caplog):
    off = ReportBatchForwarder(FakeMessageQueue(), log_flushes=False)
    off.add(_item(), 1)
    on = ReportBatchForwarder(FakeMessageQueue())

    with caplog.at_level(logging.INFO):
        off.flush()
        on.flush()

    assert _events(caplog, "receiver_batch_flushed") == []


class _Usecase:
    def execute(self, batch):
        return StoreBatchResult(reports=len(batch.reports), rejected=0, inserted=len(batch.reports))


def _consumer(queue, **kwargs) -> SqsReportConsumer:
    return SqsReportConsumer(
        queue=queue, usecase=_Usecase(), receive_max=10, wait_seconds=0, probe=lambda: None, **kwargs
    )


def _queue_with_one_report() -> FakeMessageQueue:
    queue = FakeMessageQueue()
    queue.enqueue([ReportBatch(items=[_item(), _item()]).to_json()])
    return queue


def test_store_worker_logs_one_line_per_successful_round(caplog):
    with caplog.at_level(logging.INFO):
        _consumer(_queue_with_one_report()).run_once()

    (obs,) = _events(caplog, "store_batch_stored")
    payload = obs["payload"]
    assert payload["queue_messages"] == 1
    assert payload["reports"] == 2
    assert payload["hub_statuses"] == 0
    assert payload["acks"] == 0
    assert payload["store_ms"] >= 0 and payload["complete_ms"] >= 0
    assert "oldest_age_ms" not in payload  # 큐가 보낸 시각을 안 알려 주면 싣지 않는다


def test_store_worker_reports_age_of_the_oldest_message_when_the_queue_says_when_it_was_sent(caplog):
    class AgedQueue(FakeMessageQueue):
        def dequeue(self, max_messages, wait_seconds):
            now = int(time.time() * 1000)
            return [
                m.model_copy(update={"sent_at_ms": now - 1500})
                for m in super().dequeue(max_messages, wait_seconds)
            ]

    queue = AgedQueue()
    queue.enqueue([ReportBatch(items=[_item()]).to_json()])

    with caplog.at_level(logging.INFO):
        _consumer(queue).run_once()

    (obs,) = _events(caplog, "store_batch_stored")
    assert 1500 <= obs["payload"]["oldest_age_ms"] < 5000


def test_store_worker_logs_nothing_when_switched_off_when_empty_or_when_it_fails(caplog):
    failing = SqsReportConsumer(
        queue=_queue_with_one_report(),
        usecase=type("U", (), {"execute": lambda self, b: (_ for _ in ()).throw(ConnectionError("x"))})(),
        receive_max=10,
        wait_seconds=0,
        probe=lambda: None,
    )
    with caplog.at_level(logging.INFO):
        _consumer(_queue_with_one_report(), log_batches=False).run_once()
        _consumer(FakeMessageQueue()).run_once()
        try:
            failing.run_once()
        except ConnectionError:
            pass

    assert _events(caplog, "store_batch_stored") == []


def test_sqs_adapter_asks_for_sent_timestamp_and_maps_it():
    client = _FakeSqsClient()
    client.messages_to_return = [
        {
            "Body": "a",
            "ReceiptHandle": "rh-a",
            "Attributes": {"ApproximateReceiveCount": "1", "SentTimestamp": "1764900000123"},
        },
        {"Body": "b", "ReceiptHandle": "rh-b", "Attributes": {"ApproximateReceiveCount": "1"}},
    ]
    queue = SqsMessageQueue(client=client, queue_url=QUEUE_URL)

    messages = queue.dequeue(max_messages=10, wait_seconds=0)

    assert [m.sent_at_ms for m in messages] == [1764900000123, None]
    ((_, kw),) = client.calls
    assert "SentTimestamp" in kw["AttributeNames"]
    assert isinstance(messages[0], QueueMessage)
