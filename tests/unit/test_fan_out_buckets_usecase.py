"""`FanOutBucketsUsecase` — 계산 시작 신호 하나를 버킷 작업 `buckets` 개로 펼쳐 버킷 큐에 넣는다.

한 주기보다 오래된 신호는 펼치지 않고 버린다. 그 사이 다음 신호가 이미 왔다.
"""

import logging
from datetime import UTC, datetime, timedelta

import pytest

from app.core.application.control.fan_out_buckets_usecase import FanOutBucketsUsecase
from app.core.ports.contracts.queue_job import QueueJob
from app.core.ports.contracts.schedule_job import ScheduleBucketJob, ScheduleTriggerJob
from app.core.ports.external.job_queue import JobQueue

TICK = datetime(2026, 10, 31, 3, 5, tzinfo=UTC)
PERIOD = timedelta(minutes=5)


class _JobQueue(JobQueue):
    def __init__(self, fail_at: int | None = None) -> None:
        self.jobs: list[QueueJob] = []
        self.fail_at = fail_at

    async def enqueue(self, job: QueueJob) -> None:
        if len(self.jobs) == self.fail_at:
            raise RuntimeError("schedule_bucket queue refused a job")
        self.jobs.append(job)


def _usecase(bucket_queue: JobQueue, now: datetime) -> FanOutBucketsUsecase:
    return FanOutBucketsUsecase(bucket_queue, max_age=PERIOD, clock=lambda: now)


@pytest.mark.asyncio
async def test_a_trigger_becomes_one_bucket_job_per_k() -> None:
    bucket_queue = _JobQueue()

    await _usecase(bucket_queue, now=TICK + timedelta(seconds=3)).execute(
        ScheduleTriggerJob(tick_at=TICK, buckets=3)
    )

    assert bucket_queue.jobs == [ScheduleBucketJob(tick_at=TICK, buckets=3, k=k) for k in range(3)]


@pytest.mark.asyncio
async def test_a_trigger_exactly_one_period_old_is_still_fanned_out() -> None:
    bucket_queue = _JobQueue()

    await _usecase(bucket_queue, now=TICK + PERIOD).execute(ScheduleTriggerJob(tick_at=TICK, buckets=2))

    assert len(bucket_queue.jobs) == 2


@pytest.mark.asyncio
async def test_a_trigger_older_than_one_period_is_dropped(caplog) -> None:
    bucket_queue = _JobQueue()

    with caplog.at_level(logging.WARNING):
        await _usecase(bucket_queue, now=TICK + PERIOD + timedelta(seconds=1)).execute(
            ScheduleTriggerJob(tick_at=TICK, buckets=2)
        )

    assert bucket_queue.jobs == []
    assert any(getattr(r, "_obs", {}).get("event") == "schedule_trigger_stale" for r in caplog.records)


@pytest.mark.asyncio
async def test_a_queue_failure_is_raised_so_the_trigger_stays() -> None:
    # 신호가 큐에 남아 다시 오면 처음부터 다시 펼친다. 두 번 들어간 버킷은 버킷 계산이 명령 하나로 거른다.
    with pytest.raises(RuntimeError):
        await _usecase(_JobQueue(fail_at=1), now=TICK).execute(ScheduleTriggerJob(tick_at=TICK, buckets=3))
