"""`ReportBatchForwarder` — 받은 보고를 묶어 큐에 넣고, 전부 들어간 뒤에만 token 을 돌려준다.

MQTT 를 모른다. token 은 구독기가 PUBACK 에 쓸 정수(paho 의 mid)일 뿐이다.
"""

from datetime import UTC, datetime

import pytest

from app.core.ports.contracts.queue_message import ReportBatch, ReportItem
from app.entrypoints.receiver.forwarder import FlushFailed, ReportBatchForwarder
from tests.conftest import FakeMessageQueue

MAX_ITEMS = 200
MAX_BYTES = 200_000
MAX_WAIT = 0.5


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class _FailingQueue(FakeMessageQueue):
    """`enqueue` 가 호출마다 미리 정해 둔 index 들을 실패로 돌려준다. 실패한 본문은 넣지 않는다."""

    def __init__(self, failures_per_call: list[list[int]]):
        super().__init__()
        self.failures_per_call = failures_per_call
        self.enqueue_calls: list[list[str]] = []

    def enqueue(self, bodies: list[str]) -> list[int]:
        self.enqueue_calls.append(list(bodies))
        call = len(self.enqueue_calls) - 1
        failed = self.failures_per_call[call] if call < len(self.failures_per_call) else []
        super().enqueue([b for i, b in enumerate(bodies) if i not in failed])
        return list(failed)


def _item(i: int, raw: str | None = None) -> ReportItem:
    return ReportItem(
        hub_mac=f"AA:BB:CC:DD:EE:{i % 256:02X}",
        received_at=datetime(2026, 10, 28, 10, 55, i % 60, tzinfo=UTC),
        raw=raw if raw is not None else f'{{"seq":{i}}}',
    )


def _forwarder(queue, clock, sleeps=None):
    return ReportBatchForwarder(
        queue,
        max_items=MAX_ITEMS,
        max_bytes=MAX_BYTES,
        max_wait_seconds=MAX_WAIT,
        monotonic=clock,
        sleep=(sleeps.append if sleeps is not None else lambda _s: None),
    )


def _drain(queue) -> list[ReportBatch]:
    return [ReportBatch.from_json(m.body) for m in queue.dequeue(max_messages=100, wait_seconds=0)]


def test_empty_forwarder_is_never_due_and_flush_returns_nothing():
    clock = _Clock()
    forwarder = _forwarder(FakeMessageQueue(), clock)

    assert forwarder.due() is False
    assert forwarder.flush() == []


def test_two_hundred_items_are_due_at_once_and_all_tokens_come_back_in_order():
    clock = _Clock()
    queue = FakeMessageQueue()
    forwarder = _forwarder(queue, clock)
    for i in range(MAX_ITEMS):
        forwarder.add(_item(i), token=100 + i)

    assert forwarder.due() is True
    tokens = forwarder.flush()

    assert tokens == [100 + i for i in range(MAX_ITEMS)]
    batches = _drain(queue)
    assert sum(len(b.items) for b in batches) == MAX_ITEMS
    assert [it.raw for b in batches for it in b.items] == [f'{{"seq":{i}}}' for i in range(MAX_ITEMS)]
    assert forwarder.due() is False


def test_fewer_items_become_due_only_after_the_wait():
    clock = _Clock()
    forwarder = _forwarder(FakeMessageQueue(), clock)
    forwarder.add(_item(0), token=1)

    assert forwarder.due() is False
    clock.now += MAX_WAIT - 0.01
    assert forwarder.due() is False
    clock.now += 0.02
    assert forwarder.due() is True


def test_oversized_buffer_is_split_into_messages_under_the_byte_limit():
    clock = _Clock()
    queue = FakeMessageQueue()
    forwarder = _forwarder(queue, clock)
    big = "x" * 60_000
    for i in range(5):  # 5 × 60KB 본문 → 200KB 한 통에 안 들어간다
        forwarder.add(_item(i, raw=big), token=i)

    assert forwarder.due() is True  # 바이트 상한을 넘어서
    tokens = forwarder.flush()

    assert tokens == [0, 1, 2, 3, 4]
    messages = queue.dequeue(max_messages=100, wait_seconds=0)
    assert len(messages) >= 2
    assert all(len(m.body.encode("utf-8")) <= MAX_BYTES for m in messages)
    assert sum(len(ReportBatch.from_json(m.body).items) for m in messages) == 5


def test_partial_failure_retries_only_the_failed_bodies_then_returns_every_token():
    clock = _Clock()
    sleeps: list[float] = []
    queue = _FailingQueue(failures_per_call=[[1], []])
    forwarder = _forwarder(queue, clock, sleeps)
    big = "x" * 150_000  # 본문 둘이 각각 한 통이 되게
    forwarder.add(_item(0, raw=big), token=10)
    forwarder.add(_item(1, raw=big), token=11)

    tokens = forwarder.flush()

    assert tokens == [10, 11]
    assert [len(call) for call in queue.enqueue_calls] == [2, 1]  # 둘 보냄 → 실패한 하나만 다시
    assert ReportBatch.from_json(queue.enqueue_calls[1][0]).items[0].hub_mac == _item(1).hub_mac
    assert sleeps == [0.2]
    assert len(_drain(queue)) == 2


def test_persistent_failure_raises_after_retries_returns_no_token_and_empties_the_buffer():
    clock = _Clock()
    sleeps: list[float] = []
    queue = _FailingQueue(failures_per_call=[[0], [0], [0], [0]])
    forwarder = _forwarder(queue, clock, sleeps)
    forwarder.add(_item(0), token=7)

    with pytest.raises(FlushFailed):
        forwarder.flush()

    assert sleeps == [0.2, 0.5, 1.0]
    assert len(queue.enqueue_calls) == 4  # 처음 한 번 + 재시도 셋
    assert forwarder.due() is False  # 비워졌다 — 브로커가 다시 줄 것이다
    assert forwarder.flush() == []


def test_a_single_item_over_the_byte_limit_is_refused_at_add():
    clock = _Clock()
    forwarder = _forwarder(FakeMessageQueue(), clock)

    with pytest.raises(ValueError):
        forwarder.add(_item(0, raw="x" * (MAX_BYTES + 1)), token=1)


@pytest.mark.parametrize("poison", ["￾", "￿"])
def test_an_item_with_a_character_sqs_refuses_is_refused_at_add(poison):
    clock = _Clock()
    forwarder = _forwarder(FakeMessageQueue(), clock)

    with pytest.raises(ValueError, match="SQS refuses"):
        forwarder.add(_item(0, raw=f'{{"name":"a{poison}b"}}'), token=1)

    assert forwarder.buffer == []  # JSON 이 이스케이프하지 않아 한 통 전체가 영구 거부된다 — 넣기 전에 거른다


def test_pack_splits_exactly_at_the_byte_limit_counting_the_envelope_and_commas():
    clock = _Clock()
    first, second = _item(0, raw="a" * 100), _item(1, raw="b" * 100)
    sizes = [len(it.model_dump_json().encode("utf-8")) for it in (first, second)]
    envelope = len(ReportBatch(items=[]).to_json().encode("utf-8"))
    exact = envelope + sizes[0] + len(",") + sizes[1]

    fits = ReportBatchForwarder(FakeMessageQueue(), max_bytes=exact, monotonic=clock)
    fits.add(first, token=1)
    fits.add(second, token=2)
    fits.flush()
    (body,) = [m.body for m in fits.queue.dequeue(max_messages=10, wait_seconds=0)]
    assert len(body.encode("utf-8")) == exact  # 봉투 + 항목 + 쉼표가 상한과 꼭 같으면 한 통

    splits = ReportBatchForwarder(FakeMessageQueue(), max_bytes=exact - 1, monotonic=clock)
    splits.add(first, token=1)
    splits.add(second, token=2)
    splits.flush()
    bodies = [m.body for m in splits.queue.dequeue(max_messages=10, wait_seconds=0)]
    assert sorted(len(ReportBatch.from_json(b).items) for b in bodies) == [1, 1]  # 한 바이트 넘치면 둘


def test_an_enqueue_that_raises_is_retried_like_a_failure_then_raises_flush_failed():
    class _RaisingQueue(FakeMessageQueue):
        def __init__(self):
            super().__init__()
            self.calls = 0

        def enqueue(self, bodies: list[str]) -> list[int]:
            self.calls += 1
            raise ConnectionError("queue unreachable")

    clock = _Clock()
    sleeps: list[float] = []
    queue = _RaisingQueue()
    forwarder = _forwarder(queue, clock, sleeps)
    forwarder.add(_item(0), token=1)

    with pytest.raises(FlushFailed):
        forwarder.flush()

    assert queue.calls == 4  # 처음 한 번 + 재시도 셋, 예외가 밖으로 새지 않는다
    assert sleeps == [0.2, 0.5, 1.0]


def test_a_second_add_does_not_move_the_wait_start():
    clock = _Clock()
    forwarder = _forwarder(FakeMessageQueue(), clock)
    forwarder.add(_item(0), token=1)
    started = forwarder.first_added_at

    clock.now += MAX_WAIT - 0.1
    forwarder.add(_item(1), token=2)

    assert forwarder.first_added_at == started
    clock.now += 0.1
    assert forwarder.due() is True  # 첫 항목에서 잰다 — 둘째가 시계를 되돌리지 않는다


def test_discard_empties_the_buffer_without_enqueuing():
    clock = _Clock()
    queue = FakeMessageQueue()
    forwarder = _forwarder(queue, clock)
    forwarder.add(_item(0), token=1)
    forwarder.add(_item(1), token=2)

    assert forwarder.discard() == 2

    assert forwarder.due() is False
    assert forwarder.flush() == []
    assert queue.entries == []
