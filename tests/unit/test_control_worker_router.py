"""`ControlJobRouter` — 작업 종류를 보고 usecase 를 고르기만 한다.

받을 usecase 가 없는 종류는 `ControlJobNotHandled` 로 거절한다. 거절된 메시지는 consumer 가 지우지
않으므로 큐에 남는다. 아직 받을 곳이 없는 작업도 버려지지 않는다.
"""

from datetime import UTC, datetime
from uuid import UUID

import pytest

from app.core.ports.contracts.control_job import ManualControlJob, ScheduledControlJob
from app.entrypoints.control_worker.router import ControlJobNotHandled, ControlJobRouter

COMMAND = UUID("019701ce-0000-7000-8000-000000000031")
TICK = datetime(2026, 10, 31, 3, 5, tzinfo=UTC)


class _SendCommandUsecase:
    def __init__(self) -> None:
        self.sent: list[UUID] = []

    async def execute(self, command_id: UUID) -> None:
        self.sent.append(command_id)


@pytest.mark.asyncio
async def test_a_manual_job_goes_to_send_command_with_its_id() -> None:
    send_command_usecase = _SendCommandUsecase()

    await ControlJobRouter(send_command_usecase=send_command_usecase).handle(
        ManualControlJob(command_id=COMMAND)
    )

    assert send_command_usecase.sent == [COMMAND]


@pytest.mark.asyncio
async def test_a_scheduled_job_has_no_usecase_yet() -> None:
    with pytest.raises(ControlJobNotHandled):
        await ControlJobRouter(send_command_usecase=_SendCommandUsecase()).handle(
            ScheduledControlJob(tick_at=TICK, k=0, part=0, command_ids=[COMMAND])
        )
