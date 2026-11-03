"""`ControlJobRouter` — 작업 종류를 보고 넘길 곳을 고르기만 한다.

받을 곳이 없는 종류는 `ControlJobNotHandled` 로 거절한다. 거절된 메시지는 consumer 가 지우지
않으므로 큐에 남는다. 아직 받을 곳이 없는 작업도 버려지지 않는다.
"""

from datetime import UTC, datetime
from uuid import UUID

import pytest

from app.core.ports.contracts.control_job import (
    ControlJob,
    ManualControlJob,
    ScheduledControlJob,
)
from app.entrypoints.control_worker.router import ControlJobNotHandled, ControlJobRouter

COMMAND = UUID("019701ce-0000-7000-8000-000000000031")
TICK = datetime(2026, 10, 31, 3, 5, tzinfo=UTC)
JOBS = [
    ManualControlJob(command_id=COMMAND),
    ScheduledControlJob(tick_at=TICK, k=0, part=0, command_ids=[COMMAND]),
]


@pytest.mark.asyncio
async def test_each_kind_goes_to_its_own_branch() -> None:
    seen: list[tuple[str, ControlJob]] = []

    def branch(name: str):
        async def handle(job: ControlJob) -> None:
            seen.append((name, job))

        return handle

    router = ControlJobRouter(manual=branch("manual"), scheduled=branch("scheduled"))
    for job in JOBS:
        await router.handle(job)

    assert seen == [("manual", JOBS[0]), ("scheduled", JOBS[1])]


@pytest.mark.asyncio
@pytest.mark.parametrize("job", JOBS)
async def test_a_kind_without_a_branch_is_refused(job: ControlJob) -> None:
    with pytest.raises(ControlJobNotHandled):
        await ControlJobRouter().handle(job)
