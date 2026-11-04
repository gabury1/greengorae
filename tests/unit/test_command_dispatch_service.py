"""`CommandDispatchService.dispatch` — 명령 행을 기록하고 커밋한 뒤 작업 큐에 넣는다.

큐에 못 넣어도 예외를 올리지 않는다. 기록은 이미 있고, 안 나간 명령은 와치독이 다시 넣는다.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums import CommandSource, CommandType
from app.core.domain.services.device.command_dispatch_service import CommandDispatchService
from app.core.ports.contracts.control_job import ManualControlJob

NOW = datetime(2026, 11, 4, 3, 0, tzinfo=timezone.utc)


class _Commands:
    def __init__(self) -> None:
        self.created: list[DeviceCommand] = []

    def create(self, command: DeviceCommand) -> DeviceCommand:
        self.created.append(command)
        return command


class _Queue:
    def __init__(self, fail: bool = False, log: list[str] | None = None) -> None:
        self.jobs = []
        self.fail = fail
        self.log = log if log is not None else []

    async def enqueue(self, job) -> None:
        self.log.append("enqueue")
        if self.fail:
            raise RuntimeError("queue down")
        self.jobs.append(job)


def _command() -> DeviceCommand:
    return DeviceCommand.issue(
        command_type=CommandType.HUB_STATUS,
        payload={},
        source=CommandSource.SYSTEM,
        now=NOW,
        hub_id=uuid4(),
        cmd_id=5,
    )


@pytest.mark.asyncio
async def test_it_records_then_enqueues_the_command_id() -> None:
    log: list[str] = []
    commands = _Commands()
    original_create = commands.create

    def create(command):
        log.append("create")
        return original_create(command)

    commands.create = create
    queue = _Queue(log=log)
    command = _command()

    stored = await CommandDispatchService(device_command_repository=commands, job_queue=queue).dispatch(
        command
    )

    assert log == ["create", "enqueue"]
    assert queue.jobs == [ManualControlJob(command_id=command.id)]
    assert stored is command


@pytest.mark.asyncio
async def test_a_queue_failure_is_logged_not_raised(caplog) -> None:
    command = _command()

    with caplog.at_level(logging.ERROR):
        stored = await CommandDispatchService(
            device_command_repository=_Commands(), job_queue=_Queue(fail=True)
        ).dispatch(command)

    assert stored is command
    assert any(getattr(r, "_obs", {}).get("event") == "command_enqueue_failed" for r in caplog.records)
