"""`app.entrypoints.store_worker` — 저장 워커 프로세스의 진입점.

`main` 이 최상위다. 프로세스 틀 안에서 큐를 붙여 조립하고, 시그널과 루프(`serve`)를 쥔다.
consumer 는 한 바퀴(`run_once`)만 안다. 조립은 `test_store_worker_build.py` 가 본다.
"""

import json
import threading
from contextlib import contextmanager
from datetime import UTC, datetime

import pytest

import app.entrypoints.store_worker.__main__ as entry
from app.core.ports.contracts.queue_message import ReportBatch, ReportItem
from app.entrypoints.store_worker.consumer import SqsReportConsumer
from app.entrypoints.store_worker.store_report_batch_usecase import StoreBatchResult
from tests.conftest import FakeMessageQueue


class FakeConsumer:
    def __init__(self, events: list[str]):
        self.events = events


@pytest.fixture()
def events(monkeypatch) -> list[str]:
    events: list[str] = []

    @contextmanager
    def fake_runtime(settings):
        events.append("enter")
        try:
            yield object()
        finally:
            events.append("exit")

    def fake_build(settings, queue):
        events.append(f"build:{queue.queue_url}")
        return FakeConsumer(events)

    monkeypatch.setattr(entry, "runtime", fake_runtime)

    def fake_client(**kwargs):
        events.append(f"client:read_timeout={kwargs['read_timeout_seconds']}")
        return object()

    monkeypatch.setattr(entry, "make_sqs_client", fake_client)
    monkeypatch.setattr(entry, "build", fake_build)
    handlers: dict = {}

    def fake_signal(signum, handler):
        events.append(f"signal:{signum}")
        handlers[signum] = handler

    def fake_serve(consumer, stopping):
        events.append("serve")
        # 시그널이 오면 main 이 쥔 멈춤 신호가 선다
        handlers[entry.signal.SIGTERM](entry.signal.SIGTERM, None)
        events.append(f"stopping:{stopping.is_set()}")

    monkeypatch.setattr(entry.signal, "signal", fake_signal)
    monkeypatch.setattr(entry, "serve", fake_serve)
    return events


def test_main_builds_on_the_report_queue_and_runs_inside_the_runtime(monkeypatch, events):
    monkeypatch.setenv("TEMPIO_REPORT_QUEUE_URL", "http://localhost:9324/000000000000/tempio-report")

    assert entry.main() == 0

    assert events[0] == "enter"
    # long poll 대기(기본 20초)보다 읽기 상한이 커야 빈 큐에서 `ReadTimeoutError` 가 안 난다
    assert events[1] == "client:read_timeout=25"
    assert events[2] == "build:http://localhost:9324/000000000000/tempio-report"
    assert events[-3:] == ["serve", "stopping:True", "exit"]
    assert sum(e.startswith("signal:") for e in events) == 2


def test_main_refuses_to_start_without_a_queue_url(monkeypatch, events):
    monkeypatch.setenv("TEMPIO_REPORT_QUEUE_URL", "")

    assert entry.main() == 2

    assert events == ["enter", "exit"]


def _queue_with_one_batch() -> FakeMessageQueue:
    raw = {"node_id": "9e:1f:00:00:0b:02", "node_type": "sensor", "temperature": 24.5, "humidity": 40.0}
    item = ReportItem(
        hub_mac="9E:1F:00:00:0B:01", received_at=datetime(2026, 10, 29, tzinfo=UTC), raw=json.dumps(raw)
    )
    # visibility 0 — 지우지 못한 통이 다음 바퀴에 바로 다시 보인다
    queue = FakeMessageQueue(visibility_seconds=0.0, monotonic=lambda: 0.0)
    queue.enqueue([ReportBatch(items=[item]).to_json()])
    return queue


def test_serve_keeps_going_after_a_failed_round_until_stopped(caplog):
    stopping = threading.Event()
    rounds: list[str] = []

    class FailOnceThenStop:
        def execute(self, batch):
            rounds.append("call")
            if len(rounds) == 1:
                raise ConnectionError("db down")
            stopping.set()
            return StoreBatchResult(reports=1, rejected=0)

    queue = _queue_with_one_batch()
    consumer = SqsReportConsumer(queue, FailOnceThenStop(), receive_max=10, wait_seconds=0)
    # 회귀(통이 사라짐 · 멈춤 신호를 안 봄)면 루프가 끝나지 않는다 — 몇 바퀴 뒤 `serve` 가
    # 삼키지 않는 예외로 빠져나와 실패한다
    dequeue = queue.dequeue
    dequeues: list[int] = []

    def bounded_dequeue(max_messages, wait_seconds):
        dequeues.append(1)
        if len(dequeues) > 5:
            raise SystemExit("serve did not stop")
        return dequeue(max_messages, wait_seconds)

    queue.dequeue = bounded_dequeue

    entry.serve(consumer, stopping)

    assert rounds == ["call", "call"]
    assert queue.entries == []
    events = [r._obs["event"] for r in caplog.records if hasattr(r, "_obs")]
    assert events.count("store_batch_failed") == 1


def test_serve_does_not_start_a_round_once_stopping():
    stopping = threading.Event()
    stopping.set()
    rounds: list[str] = []

    class Consumer:
        def run_once(self):
            rounds.append("round")
            # 회귀면 바퀴가 돈다 — `serve` 가 삼키지 않는 예외로 빠져나와 끝없이 돌지 않게 한다
            raise SystemExit("serve started a round after stopping")

    entry.serve(Consumer(), stopping)

    assert rounds == []
