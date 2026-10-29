"""`app.entrypoints.receiver.__main__` — 구독기와 전송기를 잇는 순서: 큐에 들어간 것만, 그 순서대로 ACK.

구독기는 가짜(부른 것만 기록), 전송기는 진짜 `ReportBatchForwarder` + `FakeMessageQueue` 다.
`stop` 은 `wait` 가 돌려줄 값을 미리 정해 둔 가짜라 바퀴 수와 쉰 시간을 그대로 잰다.
"""

from contextlib import contextmanager
from datetime import UTC, datetime

import pytest

import app.entrypoints.receiver.__main__ as entry
from app.core.ports.contracts.queue_message import ReportItem
from app.entrypoints.receiver.forwarder import ReportBatchForwarder
from tests.conftest import FakeMessageQueue

TICK = 0.1


class _FakeSubscriber:
    """부른 것을 기록한다. `redeliver` 를 주면 `start` 때마다 그 항목을 전송기에 넣는다(브로커 재전달 흉내)."""

    def __init__(self, forwarder: ReportBatchForwarder | None = None, redeliver: list[int] | None = None):
        self.calls: list[tuple] = []
        self.forwarder = forwarder
        self.redeliver = redeliver or []

    def start(self) -> None:
        self.calls.append(("start",))
        for token in self.redeliver:
            self.forwarder.add(_item(token), token=token)

    def ack(self, mids: list[int]) -> None:
        self.calls.append(("ack", list(mids)))

    def stop(self) -> None:
        self.calls.append(("stop",))

    def unsubscribe(self) -> None:
        self.calls.append(("unsubscribe",))


class _ScriptedStop:
    """`wait` 가 `script` 를 앞에서부터 돌려주고, 다 쓰면 True(멈춤)를 돌려준다. 받은 timeout 을 기록한다.

    `on_tick` 을 주면 flush 간격의 `wait` 마다 부른다 — 그 사이 새 보고가 도착한 것을 흉내 낸다.
    """

    def __init__(self, script: list[bool], on_tick=None):
        self.script = list(script)
        self.waits: list[float] = []
        self.on_tick = on_tick

    def wait(self, timeout: float) -> bool:
        self.waits.append(timeout)
        if self.on_tick is not None and timeout == TICK:
            self.on_tick()
        return self.script.pop(0) if self.script else True


class _DownQueue(FakeMessageQueue):
    """큐가 죽었다 — 넘긴 본문 전부를 실패로 돌려준다."""

    def enqueue(self, bodies: list[str]) -> list[int]:
        return list(range(len(bodies)))


class _FlakyQueue(FakeMessageQueue):
    """`outcomes` 를 호출마다 하나씩 쓴다 — False 면 전부 실패, True 면 넣는다. 다 쓰면 넣는다."""

    def __init__(self, outcomes: list[bool]):
        super().__init__()
        self.outcomes = list(outcomes)

    def enqueue(self, bodies: list[str]) -> list[int]:
        if self.outcomes and not self.outcomes.pop(0):
            return list(range(len(bodies)))
        return super().enqueue(bodies)


def _item(i: int) -> ReportItem:
    return ReportItem(
        hub_mac="AA:BB:CC:DD:EE:FF",
        received_at=datetime(2026, 10, 29, 10, 0, i % 60, tzinfo=UTC),
        raw=f'{{"seq":{i}}}',
    )


def _forwarder(queue, *, max_items: int = 200) -> ReportBatchForwarder:
    return ReportBatchForwarder(queue, max_items=max_items, retry_delays=(), sleep=lambda _s: None)


@pytest.fixture
def no_jitter(monkeypatch):
    monkeypatch.setattr(entry.random, "uniform", lambda low, high: 1.0)


def test_flush_and_ack_does_nothing_when_the_forwarder_is_not_due():
    subscriber = _FakeSubscriber()
    queue = FakeMessageQueue()
    forwarder = _forwarder(queue)
    forwarder.add(_item(1), token=5)  # 하나뿐이고 시간도 안 흘렀다 — 아직 때가 아니다

    assert entry.flush_and_ack(subscriber, forwarder) is False

    assert subscriber.calls == []
    assert queue.entries == []


def test_flush_and_ack_acks_the_tokens_in_order_once_they_are_in_the_queue():
    subscriber = _FakeSubscriber()
    queue = FakeMessageQueue()
    forwarder = _forwarder(queue, max_items=3)
    for i, token in enumerate([5, 6, 7], start=1):
        forwarder.add(_item(i), token=token)

    assert entry.flush_and_ack(subscriber, forwarder) is True

    assert len(queue.entries) == 1
    assert subscriber.calls == [("ack", [5, 6, 7])]


def test_run_flushes_what_was_left_acks_then_stops_without_unsubscribing():
    queue = FakeMessageQueue()
    forwarder = _forwarder(queue)
    subscriber = _FakeSubscriber()
    stop = _ScriptedStop([False])  # 한 바퀴 돈 뒤 멈춤
    forwarder.add(_item(1), token=3)  # 때가 안 됐어도 끝낼 때는 넣고 ACK 한다

    entry.run(subscriber, forwarder, stop, flush_interval_seconds=TICK)

    assert subscriber.calls == [("start",), ("ack", [3]), ("stop",)]
    assert ("unsubscribe",) not in subscriber.calls
    assert len(queue.entries) == 1
    assert stop.waits == [TICK, TICK]


def test_run_leaves_messages_unacked_when_the_final_flush_fails():
    forwarder = _forwarder(_DownQueue())
    subscriber = _FakeSubscriber()
    forwarder.add(_item(1), token=3)

    entry.run(subscriber, forwarder, _ScriptedStop([]), flush_interval_seconds=TICK)

    assert subscriber.calls == [("start",), ("stop",)]


def test_a_failed_flush_stops_discards_the_rest_and_starts_again_without_ack():
    forwarder = _forwarder(FakeMessageQueue(), max_items=1)

    class _DownWhileMoreArrives(FakeMessageQueue):
        """넣으려는 사이에 루프 스레드가 뒷 보고(10)를 버퍼에 넣고, 큐는 실패한다."""

        def enqueue(self, bodies: list[str]) -> list[int]:
            forwarder.add(_item(10), token=10)
            return list(range(len(bodies)))

    forwarder.queue = _DownWhileMoreArrives()
    subscriber = _FakeSubscriber()
    forwarder.add(_item(9), token=9)  # max_items=1 이라 첫 바퀴에 보낼 때다

    entry.run(subscriber, forwarder, _ScriptedStop([False]), flush_interval_seconds=TICK)

    # 멈추고 · 뒷 항목까지 버리고 · 다시 붙는다. 10 을 남겨 두면 9 는 미확인인데 10 을 먼저 ACK 하게 된다.
    assert subscriber.calls == [("start",), ("stop",), ("start",), ("ack", []), ("stop",)]
    assert forwarder.due() is False


def test_consecutive_failures_back_off_and_a_success_resets_the_count(no_jitter):
    # 실패 · 실패 · 실패 · 성공 · 실패 · 실패. 바퀴마다 새 보고가 하나 온다.
    queue = _FlakyQueue([False, False, False, True, False, False])
    forwarder = _forwarder(queue, max_items=1)
    subscriber = _FakeSubscriber()
    arrived = iter(range(1, 100))

    def arrive() -> None:
        token = next(arrived)
        forwarder.add(_item(token), token=token)

    stop = _ScriptedStop([False] * 9, on_tick=arrive)

    entry.run(subscriber, forwarder, stop, flush_interval_seconds=TICK, restart_max_seconds=30.0)

    # 첫 실패는 바로 다시 붙고, 연달아 실패하면 1 · 2 초. 성공 뒤 실패는 다시 바로, 그다음 1 초.
    assert stop.waits == [TICK, TICK, 1.0, TICK, 2.0, TICK, TICK, TICK, 1.0, TICK]
    assert [call for call in subscriber.calls if call[0] == "ack"] == [("ack", [4]), ("ack", [7])]


def test_the_backoff_is_capped_by_restart_max_seconds(no_jitter):
    forwarder = _forwarder(_DownQueue(), max_items=1)
    subscriber = _FakeSubscriber(forwarder, redeliver=[1])
    stop = _ScriptedStop([False] * 12)

    entry.run(subscriber, forwarder, stop, flush_interval_seconds=TICK, restart_max_seconds=3.0)

    backoffs = [w for w in stop.waits if w != TICK]
    assert backoffs == [1.0, 2.0, 3.0, 3.0, 3.0, 3.0]  # 마지막 3.0 에서 스크립트가 다해 멈춘다


def test_a_stop_during_the_backoff_ends_without_starting_again(no_jitter):
    forwarder = _forwarder(_DownQueue(), max_items=1)
    subscriber = _FakeSubscriber(forwarder, redeliver=[1])
    stop = _ScriptedStop([False, False, True])  # 둘째 실패 뒤 백오프 중에 시그널

    entry.run(subscriber, forwarder, stop, flush_interval_seconds=TICK)

    assert stop.waits == [TICK, TICK, 1.0]
    assert subscriber.calls == [
        ("start",),
        ("stop",),
        ("start",),
        ("stop",),
        ("ack", []),
        ("stop",),
    ]


def test_the_signal_handler_only_sets_the_stop_event(monkeypatch):
    handlers: dict[int, object] = {}
    seen: dict[str, object] = {}
    forwarder = _forwarder(FakeMessageQueue())
    forwarder.add(_item(1), token=1)
    subscriber = _FakeSubscriber()

    @contextmanager
    def fake_runtime(settings):
        yield object()

    def fake_run(got_subscriber, got_forwarder, stop):
        handlers[entry.signal.SIGTERM](entry.signal.SIGTERM, None)
        seen["set"] = stop.is_set()

    monkeypatch.setattr(entry, "runtime", fake_runtime)
    monkeypatch.setattr(entry, "build", lambda settings: (subscriber, forwarder))
    monkeypatch.setattr(entry, "run", fake_run)
    monkeypatch.setattr(entry.signal, "signal", lambda signum, handler: handlers.__setitem__(signum, handler))

    assert entry.main() == 0

    assert seen["set"] is True
    assert set(handlers) == {entry.signal.SIGTERM, entry.signal.SIGINT}
    assert subscriber.calls == []  # flush · ACK · stop 은 메인 루프의 몫이다
    assert len(forwarder.buffer) == 1
