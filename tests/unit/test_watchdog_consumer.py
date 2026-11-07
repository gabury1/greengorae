"""`WatchdogJobConsumer` — `watchdog_check` 큐 하나를 꺼내 핸들러에 넘기고, 핸들러가 끝낸 메시지만 지운다.

큐는 `tests/conftest.py:FakeMessageQueue` 로, 핸들러는 받은 작업을 적어 두는 함수로 세운다.
"""

import logging
from datetime import UTC, datetime

import pytest

from app.core.ports.contracts.queue_message import QueueMessage
from app.core.ports.contracts.watchdog_job import WatchdogJob
from app.entrypoints.watchdog.consumer import WatchdogJobConsumer
from tests.conftest import FakeMessageQueue

AT = datetime(2026, 10, 31, 3, 4, tzinfo=UTC)
LATER = datetime(2026, 10, 31, 3, 5, tzinfo=UTC)
WAIT = 7


class _SpyQueue(FakeMessageQueue):
    """꺼낼 때 준 개수 · 대기 초를 적어 둔다. 기다리지는 않는다."""

    def __init__(self) -> None:
        super().__init__(visibility_seconds=30.0, monotonic=lambda: 0.0)
        self.dequeues: list[tuple[int, int]] = []

    def dequeue(self, max_messages: int, wait_seconds: int) -> list[QueueMessage]:
        self.dequeues.append((max_messages, wait_seconds))
        return super().dequeue(max_messages, wait_seconds)


class _Handler:
    def __init__(self, fail_on: set[datetime] | None = None) -> None:
        self.handled: list[WatchdogJob] = []
        self.fail_on = fail_on or set()

    async def __call__(self, job: WatchdogJob) -> None:
        self.handled.append(job)
        if job.at in self.fail_on:
            raise RuntimeError("db down")


def _consumer(queue: _SpyQueue, handler: _Handler) -> WatchdogJobConsumer:
    return WatchdogJobConsumer(watchdog_check=queue, handle=handler, receive_max=10, wait_seconds=WAIT)


@pytest.mark.asyncio
async def test_a_round_waits_on_the_queue_and_hands_every_job_over() -> None:
    queue, handler = _SpyQueue(), _Handler()
    queue.enqueue([WatchdogJob(at=AT).to_json(), WatchdogJob(at=LATER).to_json()])

    await _consumer(queue, handler).run_once()

    assert queue.dequeues == [(10, WAIT)]
    assert handler.handled == [WatchdogJob(at=AT), WatchdogJob(at=LATER)]
    assert queue.entries == []


@pytest.mark.asyncio
async def test_an_empty_queue_is_one_wait_and_nothing_else() -> None:
    queue, handler = _SpyQueue(), _Handler()

    await _consumer(queue, handler).run_once()

    assert queue.dequeues == [(10, WAIT)]
    assert handler.handled == []


@pytest.mark.asyncio
async def test_only_the_jobs_whose_handler_finished_are_deleted() -> None:
    queue, handler = _SpyQueue(), _Handler(fail_on={AT})
    queue.enqueue([WatchdogJob(at=AT).to_json(), WatchdogJob(at=LATER).to_json()])

    await _consumer(queue, handler).run_once()

    # 실패한 메시지는 남는다. 가시성 시간이 끝나면 다시 보이고, 받은 횟수가 차면 DLQ 로 간다.
    assert [WatchdogJob.from_json(entry.body) for entry in queue.entries] == [WatchdogJob(at=AT)]


@pytest.mark.asyncio
async def test_an_unreadable_body_is_logged_and_left_for_the_dlq(caplog) -> None:
    queue, handler = _SpyQueue(), _Handler()
    queue.enqueue(['{"version": 1, "kind": "manual"}', WatchdogJob(at=AT).to_json()])

    with caplog.at_level(logging.ERROR):
        await _consumer(queue, handler).run_once()

    # 넣는 쪽 버그라 지우면 원인을 볼 메시지가 사라진다. 함께 꺼낸 읽히는 작업은 그대로 처리하고 지운다.
    assert [entry.body for entry in queue.entries] == ['{"version": 1, "kind": "manual"}']
    assert handler.handled == [WatchdogJob(at=AT)]
    assert any(getattr(r, "_obs", {}).get("event") == "watchdog_job_invalid" for r in caplog.records)
