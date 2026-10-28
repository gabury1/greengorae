"""`MessageQueue` 포트의 계약 — 어떤 어댑터든 같은 약속을 지켜야 한다.

`MessageQueueContract` 는 fixture 둘(`queue` · `advance`)을 구현이 채우면 그대로 돈다.
여기서는 테스트 대역 `FakeMessageQueue` 로, 통합 테스트는 같은 클래스를 ElasticMQ 로 돌린다.
"""

import pytest

from app.core.ports.external.message_queue import MessageQueue
from tests.conftest import FakeMessageQueue

VISIBILITY_SECONDS = 5.0


class MessageQueueContract:
    @pytest.fixture
    def queue(self) -> MessageQueue:
        raise NotImplementedError

    @pytest.fixture
    def advance(self):
        """`visibility_seconds` 만큼 시간을 흘려보내는 함수. 인메모리는 가짜 시계, 실물은 sleep."""
        raise NotImplementedError

    def test_sent_bodies_all_come_back_once_with_a_handle(self, queue: MessageQueue):
        # NOTE: 순서는 재지 않는다 — standard SQS 는 한 묶음 안에서도 순서를 약속하지 않는다(ElasticMQ 실측 a·c·b).
        assert queue.enqueue(["a", "b", "c"]) == []

        messages = queue.dequeue(max_messages=10, wait_seconds=0)

        assert sorted(m.body for m in messages) == ["a", "b", "c"]
        assert all(m.handle for m in messages)
        assert len({m.handle for m in messages}) == 3
        assert [m.received_count for m in messages] == [1, 1, 1]

    def test_deleted_messages_never_come_back(self, queue: MessageQueue, advance):
        queue.enqueue(["a", "b"])
        messages = queue.dequeue(max_messages=10, wait_seconds=0)

        queue.complete([m.handle for m in messages])
        advance()

        assert queue.dequeue(max_messages=10, wait_seconds=0) == []

    def test_received_but_not_deleted_messages_reappear_after_visibility(self, queue: MessageQueue, advance):
        queue.enqueue(["a"])
        first = queue.dequeue(max_messages=10, wait_seconds=0)

        assert queue.dequeue(max_messages=10, wait_seconds=0) == []
        advance()
        again = queue.dequeue(max_messages=10, wait_seconds=0)

        assert [m.body for m in again] == ["a"]
        assert again[0].received_count == first[0].received_count + 1

    def test_receive_caps_at_max_messages(self, queue: MessageQueue):
        queue.enqueue([str(i) for i in range(7)])

        assert len(queue.dequeue(max_messages=3, wait_seconds=0)) == 3

    def test_empty_queue_returns_nothing(self, queue: MessageQueue):
        assert queue.dequeue(max_messages=10, wait_seconds=0) == []
        assert queue.enqueue([]) == []


class TestFakeMessageQueue(MessageQueueContract):
    @pytest.fixture
    def clock(self):
        state = {"now": 1000.0}

        def now() -> float:
            return state["now"]

        now.state = state  # type: ignore[attr-defined]
        return now

    @pytest.fixture
    def queue(self, clock) -> MessageQueue:
        return FakeMessageQueue(visibility_seconds=VISIBILITY_SECONDS, monotonic=clock)

    @pytest.fixture
    def advance(self, clock):
        def _advance():
            clock.state["now"] += VISIBILITY_SECONDS + 0.001

        return _advance

    def test_is_a_message_queue(self, queue):
        assert isinstance(queue, MessageQueue)
