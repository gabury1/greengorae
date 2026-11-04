"""`ScheduleJobConsumer` — `schedule_trigger` 큐를 먼저 비우고, 핸들러가 끝낸 메시지만 지운다.

큐는 `tests/conftest.py:FakeMessageQueue` 로, 핸들러는 받은 작업을 적어 두는 함수로 세운다.
"""

import logging
from datetime import UTC, datetime

import pytest

from app.core.ports.contracts.queue_message import QueueMessage
from app.core.ports.contracts.schedule_job import ScheduleBucketJob, ScheduleJob, ScheduleTriggerJob
from app.entrypoints.scheduler.consumer import ScheduleJobConsumer
from tests.conftest import FakeMessageQueue

TICK = datetime(2026, 10, 31, 3, 5, tzinfo=UTC)
LATER = datetime(2026, 10, 31, 3, 10, tzinfo=UTC)
WAIT = 7


class _SpyQueue(FakeMessageQueue):
    """꺼낼 때 준 대기 초를 적어 둔다. 기다리지는 않는다."""

    def __init__(self) -> None:
        super().__init__(visibility_seconds=30.0, monotonic=lambda: 0.0)
        self.waits: list[int] = []

    def dequeue(self, max_messages: int, wait_seconds: int) -> list[QueueMessage]:
        self.waits.append(wait_seconds)
        return super().dequeue(max_messages, wait_seconds)


class _Handler:
    def __init__(self, fail_on: set[datetime] | None = None) -> None:
        self.handled: list[ScheduleJob] = []
        self.fail_on = fail_on or set()

    async def __call__(self, job: ScheduleJob) -> None:
        self.handled.append(job)
        if job.tick_at in self.fail_on:
            raise RuntimeError("db down")


def _consumer(trigger: _SpyQueue, bucket: _SpyQueue, handler: _Handler) -> ScheduleJobConsumer:
    return ScheduleJobConsumer(
        schedule_trigger=trigger, schedule_bucket=bucket, handle=handler, receive_max=10, wait_seconds=WAIT
    )


def _put(queue: FakeMessageQueue, *jobs: ScheduleJob) -> None:
    queue.enqueue([job.to_json() for job in jobs])


def _bucket() -> ScheduleBucketJob:
    return ScheduleBucketJob(tick_at=TICK, buckets=1, k=0)


@pytest.mark.asyncio
async def test_trigger_queue_goes_first_and_the_bucket_queue_waits() -> None:
    trigger, bucket, handler = _SpyQueue(), _SpyQueue(), _Handler()
    _put(trigger, ScheduleTriggerJob(tick_at=TICK, buckets=1))
    _put(bucket, _bucket())

    await _consumer(trigger, bucket, handler).run_once()

    assert handler.handled == [ScheduleTriggerJob(tick_at=TICK, buckets=1)]
    assert bucket.waits == []
    assert len(bucket.entries) == 1


@pytest.mark.asyncio
async def test_bucket_queue_is_taken_when_the_trigger_queue_is_empty() -> None:
    trigger, bucket, handler = _SpyQueue(), _SpyQueue(), _Handler()
    _put(bucket, _bucket())

    await _consumer(trigger, bucket, handler).run_once()

    assert handler.handled == [_bucket()]
    # 두 큐 다 기다리지 않고 들여다본다. trigger 큐에서 기다리면 bucket 이 메시지마다 그만큼 밀린다.
    assert (trigger.waits, bucket.waits) == ([0], [0])
    assert bucket.entries == []


@pytest.mark.asyncio
async def test_when_both_queues_are_empty_it_waits_on_the_trigger_queue() -> None:
    trigger, bucket, handler = _SpyQueue(), _SpyQueue(), _Handler()

    await _consumer(trigger, bucket, handler).run_once()

    assert handler.handled == []
    assert trigger.waits == [0, WAIT]
    assert bucket.waits == [0]


@pytest.mark.asyncio
async def test_only_the_jobs_whose_handler_finished_are_deleted() -> None:
    trigger, bucket = _SpyQueue(), _SpyQueue()
    handler = _Handler(fail_on={TICK})
    _put(
        bucket,
        ScheduleBucketJob(tick_at=TICK, buckets=1, k=0),
        ScheduleBucketJob(tick_at=LATER, buckets=1, k=0),
    )

    await _consumer(trigger, bucket, handler).run_once()

    # 실패한 메시지는 남는다. 가시성 시간이 끝나면 다시 보이고, 받은 횟수가 차면 DLQ 로 간다.
    assert [ScheduleJob.from_json(entry.body) for entry in bucket.entries] == [
        ScheduleBucketJob(tick_at=TICK, buckets=1, k=0)
    ]
    assert len(handler.handled) == 2


@pytest.mark.asyncio
async def test_an_unreadable_body_is_logged_and_left_for_the_dlq(caplog) -> None:
    trigger, bucket, handler = _SpyQueue(), _SpyQueue(), _Handler()
    trigger.enqueue(['{"version": 1, "kind": "watchdog"}'])
    _put(trigger, ScheduleTriggerJob(tick_at=TICK, buckets=1))

    with caplog.at_level(logging.ERROR):
        await _consumer(trigger, bucket, handler).run_once()

    # 넣는 쪽 버그라 지우면 원인을 볼 메시지가 사라진다. 남겨 두면 받은 횟수가 차서 DLQ 로 간다.
    # 함께 꺼낸 읽히는 작업은 그대로 처리하고 지운다.
    assert [entry.body for entry in trigger.entries] == ['{"version": 1, "kind": "watchdog"}']
    assert handler.handled == [ScheduleTriggerJob(tick_at=TICK, buckets=1)]
    assert any(getattr(r, "_obs", {}).get("event") == "schedule_job_invalid" for r in caplog.records)
