"""`ControlJobRouter` — 작업 종류를 보고 usecase 를 고르기만 한다.

수동 작업은 `SendCommandUsecase`, 자동 묶음은 `SendCommandBundleUsecase` 가 받는다.
"""

from datetime import UTC, datetime
from uuid import UUID

import pytest

from app.core.ports.contracts.control_job import ManualControlJob, ScheduledControlJob
from app.entrypoints.control_worker.router import ControlJobRouter

COMMAND = UUID("019701ce-0000-7000-8000-000000000031")
TICK = datetime(2026, 10, 31, 3, 5, tzinfo=UTC)


class _SendCommandUsecase:
    def __init__(self) -> None:
        self.sent: list[UUID] = []

    async def execute(self, command_id: UUID) -> None:
        self.sent.append(command_id)


class _SendCommandBundleUsecase:
    def __init__(self) -> None:
        self.bundles: list[list[UUID]] = []

    async def execute(self, command_ids: list[UUID]) -> None:
        self.bundles.append(command_ids)


def _router(send=None, bundle=None) -> ControlJobRouter:
    return ControlJobRouter(
        send_command_usecase=send or _SendCommandUsecase(),
        send_command_bundle_usecase=bundle or _SendCommandBundleUsecase(),
    )


@pytest.mark.asyncio
async def test_a_manual_job_goes_to_send_command_with_its_id() -> None:
    send_command_usecase = _SendCommandUsecase()

    await _router(send=send_command_usecase).handle(ManualControlJob(command_id=COMMAND))

    assert send_command_usecase.sent == [COMMAND]


@pytest.mark.asyncio
async def test_a_scheduled_job_goes_to_the_bundle_usecase_with_its_ids() -> None:
    bundle = _SendCommandBundleUsecase()
    other = UUID("019701ce-0000-7000-8000-000000000032")

    await _router(bundle=bundle).handle(
        ScheduledControlJob(tick_at=TICK, k=0, part=0, command_ids=[COMMAND, other])
    )

    assert bundle.bundles == [[COMMAND, other]]
