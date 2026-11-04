"""`ScheduleJobRouter` — 작업 종류를 보고 usecase 를 고르기만 한다.

받을 usecase 가 없는 종류는 `ScheduleJobNotHandled` 로 거절한다. 거절된 메시지는 consumer 가 지우지
않으므로 큐에 남는다. 아직 받을 곳이 없는 작업도 버려지지 않는다.
"""

from datetime import UTC, datetime

import pytest

from app.core.ports.contracts.schedule_job import ScheduleBucketJob, ScheduleTriggerJob
from app.entrypoints.scheduler.router import ScheduleJobNotHandled, ScheduleJobRouter

TICK = datetime(2026, 10, 31, 3, 5, tzinfo=UTC)


class _FanOutBucketsUsecase:
    def __init__(self) -> None:
        self.triggers: list[ScheduleTriggerJob] = []

    async def execute(self, job: ScheduleTriggerJob) -> None:
        self.triggers.append(job)


@pytest.mark.asyncio
async def test_a_trigger_goes_to_fan_out_buckets() -> None:
    fan_out_buckets_usecase = _FanOutBucketsUsecase()
    trigger = ScheduleTriggerJob(tick_at=TICK, buckets=2)

    await ScheduleJobRouter(fan_out_buckets_usecase=fan_out_buckets_usecase).handle(trigger)

    assert fan_out_buckets_usecase.triggers == [trigger]


@pytest.mark.asyncio
async def test_a_bucket_job_has_no_usecase_yet() -> None:
    with pytest.raises(ScheduleJobNotHandled):
        await ScheduleJobRouter(fan_out_buckets_usecase=_FanOutBucketsUsecase()).handle(
            ScheduleBucketJob(tick_at=TICK, buckets=2, k=1)
        )
