"""`app.entrypoints.store_worker` — 저장 워커 프로세스의 진입점.

`main` 이 최상위다. 프로세스 틀 안에서 큐를 붙여 조립하고, 시그널과 루프(`serve`)를 쥔다.
consumer 는 한 바퀴(`run_once`)만 안다. 조립은 `test_store_worker_build.py` 가 본다.
"""

import logging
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

    def fake_serve(consumer, stopping, *, retry_max_seconds):
        events.append("serve")
        events.append(f"retry_max={retry_max_seconds}")
        # 시그널이 오면 main 이 쥔 멈춤 신호가 선다
        handlers[entry.signal.SIGTERM](entry.signal.SIGTERM, None)
        events.append(f"stopping:{stopping.is_set()}")

    monkeypatch.setattr(entry.signal, "signal", fake_signal)
    monkeypatch.setattr(entry, "serve", fake_serve)
    return events


def test_main_builds_on_the_report_queue_and_runs_inside_the_runtime(monkeypatch, events):
    monkeypatch.setenv("TEMPIO_REPORT_QUEUE_URL", "http://localhost:9324/000000000000/greengorae-report")

    assert entry.main() == 0

    assert events[0] == "enter"
    # long poll 대기(기본 20초)보다 읽기 상한이 커야 빈 큐에서 `ReadTimeoutError` 가 안 난다
    assert events[1] == "client:read_timeout=25"
    assert events[2] == "build:http://localhost:9324/000000000000/greengorae-report"
    assert events[-4:] == ["serve", "retry_max=30", "stopping:True", "exit"]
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
            return StoreBatchResult(reports=1, rejected=0, inserted=1)

    queue = _queue_with_one_batch()
    consumer = SqsReportConsumer(
        queue, FailOnceThenStop(), receive_max=10, wait_seconds=0, probe=lambda: None
    )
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

    entry.serve(consumer, stopping, retry_max_seconds=30)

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

    entry.serve(Consumer(), stopping, retry_max_seconds=30)

    assert rounds == []


class FakeStopping:
    """`threading.Event` 대역 — 기다린 시간을 적고, 정해 둔 횟수가 차면 멈춤 신호가 선다."""

    def __init__(self, stop_after_waits: int | None = None):
        self.waits: list[float] = []
        self.stop_after_waits = stop_after_waits
        self.stopped = False

    def is_set(self) -> bool:
        return self.stopped

    def wait(self, timeout: float) -> bool:
        self.waits.append(timeout)
        if self.stop_after_waits is not None and len(self.waits) >= self.stop_after_waits:
            self.stopped = True
        return self.stopped


class DownThenUp:
    """첫 바퀴에서 DB 가 멈추고, `ready_after` 번째 확인에서 돌아온다. 그다음 바퀴에서 멈춤 신호를 세운다."""

    def __init__(self, stopping, ready_after: int):
        self.stopping = stopping
        self.ready_after = ready_after
        self.rounds = 0
        self.probes = 0

    def run_once(self):
        self.rounds += 1
        if self.rounds == 1:
            raise entry.DatabaseUnavailable()
        self.stopping.stopped = True

    def database_ready(self) -> bool:
        self.probes += 1
        return self.probes >= self.ready_after


def test_database_down_pauses_dequeue_with_backoff_and_alerts_once(caplog):
    stopping = FakeStopping()
    consumer = DownThenUp(stopping, ready_after=7)

    with caplog.at_level(logging.INFO):
        entry.serve(consumer, stopping, retry_max_seconds=30)

    # 멈춘 동안 바퀴를 돌지 않고(꺼내지 않고) 1 → 2 → 4 … 30 초로 늘려 가며 확인한다
    assert stopping.waits == [1, 2, 4, 8, 16, 30, 30]
    assert consumer.rounds == 2
    events = [r._obs["event"] for r in caplog.records if hasattr(r, "_obs")]
    assert events.count("store_worker_db_unavailable") == 1
    assert events.count("store_worker_db_recovered") == 1
    assert "store_batch_failed" not in events
    down = next(
        r for r in caplog.records if getattr(r, "_obs", {}).get("event") == "store_worker_db_unavailable"
    )
    assert down.levelno == logging.ERROR


def test_sigterm_while_waiting_for_the_database_stops_without_another_round():
    stopping = FakeStopping(stop_after_waits=2)
    consumer = DownThenUp(stopping, ready_after=99)

    entry.serve(consumer, stopping, retry_max_seconds=30)

    assert consumer.rounds == 1
    assert len(stopping.waits) == 2
