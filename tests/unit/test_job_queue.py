"""`JobQueue` 의 두 구현 — 같은 프로세스 안에서 바로 부르는 것과, `queue_name` 에 맞는 SQS 큐에 넣는 것.

`InProcessJobQueue` 는 앱이 SQS 작업 큐로 넘어가기 전까지 쓰고, `SqsJobQueue` 는 앱 · 스케줄러 ·
와치독이 워커에게 넘길 때 쓴다. SQS 쪽 큐는 `FakeMessageQueue` 로 세운다.
"""

import logging
from datetime import UTC, datetime
from uuid import UUID

import pytest

from app.core.adapters.outbound.queue.in_process_job_queue import InProcessJobQueue
from app.core.adapters.outbound.queue.sqs_job_queue import SqsJobQueue
from app.core.ports.contracts.control_job import (
    ControlJob,
    ManualControlJob,
    ScheduledControlJob,
)
from app.core.ports.contracts.queue_job import QueueJob, QueueName
from tests.conftest import FakeMessageQueue

COMMAND = UUID("019701ce-0000-7000-8000-000000000011")
TICK = datetime(2026, 10, 31, 3, 5, tzinfo=UTC)


class _RejectingQueue(FakeMessageQueue):
    def enqueue(self, bodies: list[str]) -> list[int]:
        return list(range(len(bodies)))


def _bodies(queue: FakeMessageQueue) -> list[ControlJob]:
    return [ControlJob.from_json(entry.body) for entry in queue.entries]


@pytest.mark.asyncio
async def test_in_process_hands_the_job_to_the_handler_right_away() -> None:
    handled: list[ControlJob] = []

    async def handle(job: ControlJob) -> None:
        handled.append(job)

    job = ManualControlJob(command_id=COMMAND)
    await InProcessJobQueue(handle).enqueue(job)

    assert handled == [job]


@pytest.mark.asyncio
async def test_in_process_swallows_a_handler_failure_and_logs_it(caplog) -> None:
    # 기록은 이미 커밋돼 있다. 부른 쪽이 「접수됨」을 답하고, 안 나간 명령은 와치독이 다시 넣는다.
    async def handle(job: ControlJob) -> None:
        raise RuntimeError("broker down")

    with caplog.at_level(logging.ERROR):
        await InProcessJobQueue(handle).enqueue(ManualControlJob(command_id=COMMAND))

    assert any(getattr(r, "_obs", {}).get("event") == "control_job_failed" for r in caplog.records)


@pytest.mark.asyncio
async def test_sqs_puts_people_on_the_manual_queue_and_ticks_on_the_auto_queue() -> None:
    manual, auto = FakeMessageQueue(), FakeMessageQueue()
    queue = SqsJobQueue(manual_command=manual, auto_command=auto)
    pressed = ManualControlJob(command_id=COMMAND)
    bundle = ScheduledControlJob(tick_at=TICK, k=0, part=0, command_ids=[COMMAND])

    for job in (pressed, bundle):
        await queue.enqueue(job)

    assert _bodies(manual) == [pressed]
    assert _bodies(auto) == [bundle]


@pytest.mark.asyncio
async def test_sqs_raises_when_the_queue_refuses_the_job() -> None:
    queue = SqsJobQueue(manual_command=_RejectingQueue(), auto_command=FakeMessageQueue())

    with pytest.raises(RuntimeError):
        await queue.enqueue(ManualControlJob(command_id=COMMAND))


class _TickJob(QueueJob):
    queue_name = QueueName.SCHEDULE_TRIGGER


@pytest.mark.asyncio
async def test_sqs_refuses_a_queue_it_was_not_given() -> None:
    # 앱 조립은 수동 · 자동 명령 큐만 준다. 스케줄 작업이 앱에서 새어 나가면 여기서 막힌다.
    queue = SqsJobQueue(manual_command=FakeMessageQueue(), auto_command=FakeMessageQueue())

    with pytest.raises(RuntimeError):
        await queue.enqueue(_TickJob())
