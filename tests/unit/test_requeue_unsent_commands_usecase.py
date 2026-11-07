"""`RequeueUnsentCommandsUsecase` — 기록만 되고 안 나간 명령을 수동 명령 큐에 다시 넣는다. 와치독 워커가 부른다.

고르는 창은 점검 기준 시각(`at`)에서 센다. 유효 시간보다 먼저 기록된 행은 이미 만료라 고르지 않고,
60초가 안 된 행은 처음 넣은 작업이 아직 가는 중일 수 있어 기다린다. 창 안의 PENDING 을 고르는
SQL 은 저장소 몫이고(통합 테스트), 여기서는 창 계산과 고른 뒤의 거르기 · 넣기를 본다.
"""

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from app.core.application.control.requeue_unsent_commands_usecase import (
    RequeueUnsentCommandsResult,
    RequeueUnsentCommandsUsecase,
)
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums import CommandSource, CommandType
from app.core.ports.contracts.control_job import ManualControlJob
from app.core.ports.contracts.queue_job import QueueJob
from app.core.ports.external.job_queue import JobQueue

AT = datetime(2026, 10, 31, 3, 4, tzinfo=UTC)
REQUEUE_AFTER = timedelta(seconds=60)
TTL = timedelta(seconds=600)
MAX_AGE = timedelta(minutes=2)


class _Commands:
    def __init__(self, rows: list[DeviceCommand]) -> None:
        self.rows = rows
        self.windows: list[tuple[datetime, datetime]] = []

    def find_unsent(self, *, created_after: datetime, created_before: datetime) -> list[DeviceCommand]:
        self.windows.append((created_after, created_before))
        return self.rows


class _JobQueue(JobQueue):
    def __init__(self, fail_at: int | None = None) -> None:
        self.jobs: list[QueueJob] = []
        self.fail_at = fail_at

    async def enqueue(self, job: QueueJob) -> None:
        if len(self.jobs) == self.fail_at:
            raise RuntimeError("manual_command queue refused a job")
        self.jobs.append(job)


def _pending(
    command_type: CommandType = CommandType.IR_SEND,
    *,
    created_at: datetime = AT - timedelta(seconds=90),
) -> DeviceCommand:
    target = DeviceCommand.TARGET_BY_TYPE[command_type]
    return DeviceCommand.issue(
        command_type=command_type,
        payload={},
        source=CommandSource.MANUAL,
        member_id=uuid4(),
        now=created_at,
        ttl=TTL,
        cmd_id=7,
        aircon_id=uuid4() if target == "aircon_id" else None,
        node_id=uuid4() if target == "node_id" else None,
        hub_id=uuid4() if target == "hub_id" else None,
    )


def _usecase(
    commands: _Commands, job_queue: JobQueue, *, now: datetime = AT + timedelta(seconds=2)
) -> RequeueUnsentCommandsUsecase:
    return RequeueUnsentCommandsUsecase(
        commands,
        job_queue=job_queue,
        requeue_after=REQUEUE_AFTER,
        command_ttl=TTL,
        max_age=MAX_AGE,
        clock=lambda: now,
    )


def _ids(job_queue: _JobQueue) -> list[UUID]:
    return [job.command_id for job in job_queue.jobs if isinstance(job, ManualControlJob)]


@pytest.mark.asyncio
async def test_the_window_runs_from_one_ttl_to_sixty_seconds_before_at() -> None:
    commands = _Commands([])

    await _usecase(commands, _JobQueue()).execute(at=AT)

    assert commands.windows == [(AT - TTL, AT - REQUEUE_AFTER)]


@pytest.mark.asyncio
async def test_an_unsent_command_goes_back_with_its_own_id() -> None:
    first, second = _pending(), _pending(CommandType.SET_WHITELIST)
    job_queue = _JobQueue()

    result = await _usecase(_Commands([first, second]), job_queue).execute(at=AT)

    assert _ids(job_queue) == [first.id, second.id]
    assert result == RequeueUnsentCommandsResult(found=2, requeued=2, skipped_one_shot=0, skipped_expired=0)


@pytest.mark.asyncio
@pytest.mark.parametrize("command_type", [CommandType.HUB_RESTART, CommandType.NODE_RESET])
async def test_a_restart_or_reset_is_not_sent_again(command_type: CommandType) -> None:
    job_queue = _JobQueue()

    result = await _usecase(_Commands([_pending(command_type)]), job_queue).execute(at=AT)

    assert job_queue.jobs == []
    assert (result.found, result.skipped_one_shot) == (1, 1)


@pytest.mark.asyncio
async def test_a_command_expired_at_at_is_not_sent_again() -> None:
    expired = _pending(created_at=AT - TTL)
    job_queue = _JobQueue()

    result = await _usecase(_Commands([expired]), job_queue).execute(at=AT)

    assert job_queue.jobs == []
    assert (result.found, result.skipped_expired) == (1, 1)


@pytest.mark.asyncio
async def test_a_job_two_minutes_old_is_still_checked() -> None:
    commands = _Commands([_pending()])

    result = await _usecase(commands, _JobQueue(), now=AT + MAX_AGE).execute(at=AT)

    assert result.requeued == 1


@pytest.mark.asyncio
async def test_a_job_older_than_two_minutes_is_skipped(caplog) -> None:
    # 와치독 워커가 멈췄다 살아나면 밀린 통이 한꺼번에 온다. 같은 명령을 통마다 넣지 않게 마지막 통만 본다.
    commands = _Commands([_pending()])
    job_queue = _JobQueue()

    with caplog.at_level(logging.WARNING):
        result = await _usecase(commands, job_queue, now=AT + MAX_AGE + timedelta(seconds=1)).execute(at=AT)

    assert commands.windows == []
    assert job_queue.jobs == []
    assert result == RequeueUnsentCommandsResult(
        found=0, requeued=0, skipped_one_shot=0, skipped_expired=0, stale=True
    )
    assert any(getattr(r, "_obs", {}).get("event") == "watchdog_job_stale" for r in caplog.records)


@pytest.mark.asyncio
async def test_a_queue_failure_is_raised() -> None:
    # 남은 명령은 PENDING 그대로라 다음 점검(1분 뒤)이 다시 고른다.
    with pytest.raises(RuntimeError):
        await _usecase(_Commands([_pending(), _pending()]), _JobQueue(fail_at=1)).execute(at=AT)


@pytest.mark.asyncio
async def test_one_run_leaves_one_log_line_with_the_counts(caplog) -> None:
    with caplog.at_level(logging.INFO):
        await _usecase(_Commands([_pending(), _pending(CommandType.HUB_RESTART)]), _JobQueue()).execute(at=AT)

    [record] = [
        r for r in caplog.records if getattr(r, "_obs", {}).get("event") == "unsent_commands_requeued"
    ]
    assert record._obs["payload"] == {
        "at": AT.isoformat(),
        "found": 2,
        "requeued": 1,
        "skipped_one_shot": 1,
        "skipped_expired": 0,
    }
