"""`ScheduleJobRouter` — 작업 종류를 보고 넘길 곳을 고르기만 한다.

받을 곳이 없는 종류는 `ScheduleJobNotHandled` 로 거절한다. 거절된 메시지는 consumer 가 지우지
않으므로 큐에 남는다. 아직 받을 곳이 없는 작업도 버려지지 않는다.
"""

from datetime import UTC, datetime

import pytest

from app.core.ports.contracts.schedule_job import BucketScheduleJob, ScheduleJob, TickScheduleJob
from app.entrypoints.scheduler.router import ScheduleJobNotHandled, ScheduleJobRouter

TICK = datetime(2026, 10, 31, 3, 5, tzinfo=UTC)
JOBS = [
    TickScheduleJob(tick_at=TICK, buckets=2),
    BucketScheduleJob(tick_at=TICK, buckets=2, k=1),
]


@pytest.mark.asyncio
async def test_each_kind_goes_to_its_own_route() -> None:
    seen: list[tuple[str, ScheduleJob]] = []

    def route(name: str):
        async def handle(job: ScheduleJob) -> None:
            seen.append((name, job))

        return handle

    router = ScheduleJobRouter(tick=route("tick"), bucket=route("bucket"))
    for job in JOBS:
        await router.handle(job)

    assert seen == [("tick", JOBS[0]), ("bucket", JOBS[1])]


@pytest.mark.asyncio
@pytest.mark.parametrize("job", JOBS)
async def test_a_kind_without_a_route_is_refused(job: ScheduleJob) -> None:
    with pytest.raises(ScheduleJobNotHandled):
        await ScheduleJobRouter().handle(job)
