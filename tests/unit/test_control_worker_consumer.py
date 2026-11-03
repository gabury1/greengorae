"""`ControlJobConsumer` — 수동 명령 큐를 먼저 비우고, 핸들러가 끝낸 메시지만 지운다.

큐는 `tests/conftest.py:FakeMessageQueue` 로, 핸들러는 받은 작업을 적어 두는 함수로 세운다.
"""

import logging
from datetime import UTC, datetime
from uuid import UUID

import pytest

from app.core.ports.contracts.control_job import ControlJob, ManualControlJob, ScheduledControlJob
from app.core.ports.contracts.queue_message import QueueMessage
from app.entrypoints.control_worker.consumer import ControlJobConsumer
from tests.conftest import FakeMessageQueue

FIRST = UUID("019701ce-0000-7000-8000-000000000021")
SECOND = UUID("019701ce-0000-7000-8000-000000000022")
TICK = datetime(2026, 10, 31, 3, 5, tzinfo=UTC)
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
    def __init__(self, fail_on: set[UUID] | None = None) -> None:
        self.handled: list[ControlJob] = []
        self.fail_on = fail_on or set()

    async def __call__(self, job: ControlJob) -> None:
        self.handled.append(job)
        if isinstance(job, ManualControlJob) and job.command_id in self.fail_on:
            raise RuntimeError("broker down")


def _consumer(manual: _SpyQueue, auto: _SpyQueue, handler: _Handler) -> ControlJobConsumer:
    return ControlJobConsumer(
        manual_command=manual, auto_command=auto, handle=handler, receive_max=10, wait_seconds=WAIT
    )


def _put(queue: FakeMessageQueue, *jobs: ControlJob) -> None:
    queue.enqueue([job.to_json() for job in jobs])


def _bundle() -> ScheduledControlJob:
    return ScheduledControlJob(tick_at=TICK, k=0, part=0, command_ids=[SECOND])


@pytest.mark.asyncio
async def test_manual_queue_goes_first_and_the_auto_queue_waits() -> None:
    manual, auto, handler = _SpyQueue(), _SpyQueue(), _Handler()
    _put(manual, ManualControlJob(command_id=FIRST))
    _put(auto, _bundle())

    await _consumer(manual, auto, handler).run_once()

    assert handler.handled == [ManualControlJob(command_id=FIRST)]
    assert auto.waits == []
    assert len(auto.entries) == 1


@pytest.mark.asyncio
async def test_auto_queue_is_taken_when_the_manual_queue_is_empty() -> None:
    manual, auto, handler = _SpyQueue(), _SpyQueue(), _Handler()
    _put(auto, _bundle())

    await _consumer(manual, auto, handler).run_once()

    assert handler.handled == [_bundle()]
    # 두 큐 다 기다리지 않고 꺼낸다. 수동 명령 큐에서 기다리면 자동 명령 큐의 묶음이 메시지마다 그만큼 늦어진다.
    assert (manual.waits, auto.waits) == ([0], [0])
    assert auto.entries == []


@pytest.mark.asyncio
async def test_when_both_queues_are_empty_it_waits_on_the_manual_queue() -> None:
    manual, auto, handler = _SpyQueue(), _SpyQueue(), _Handler()

    await _consumer(manual, auto, handler).run_once()

    assert handler.handled == []
    assert manual.waits == [0, WAIT]
    assert auto.waits == [0]


@pytest.mark.asyncio
async def test_only_the_jobs_whose_handler_finished_are_deleted() -> None:
    manual, auto = _SpyQueue(), _SpyQueue()
    handler = _Handler(fail_on={FIRST})
    _put(manual, ManualControlJob(command_id=FIRST), ManualControlJob(command_id=SECOND))

    await _consumer(manual, auto, handler).run_once()

    # 실패한 메시지는 남는다. 가시성 시간이 끝나면 다시 보이고, 받은 횟수가 한도를 넘으면 DLQ 로 간다.
    assert [ControlJob.from_json(entry.body) for entry in manual.entries] == [
        ManualControlJob(command_id=FIRST)
    ]
    assert len(handler.handled) == 2


@pytest.mark.asyncio
async def test_an_unreadable_body_is_logged_and_left_for_the_dlq(caplog) -> None:
    manual, auto, handler = _SpyQueue(), _SpyQueue(), _Handler()
    manual.enqueue(['{"version": 1, "kind": "watchdog"}'])
    _put(manual, ManualControlJob(command_id=SECOND))

    with caplog.at_level(logging.ERROR):
        await _consumer(manual, auto, handler).run_once()

    # 넣는 쪽 버그라 지우면 증거를 잃는다. 남겨 두면 받은 횟수가 차서 DLQ 로 간다(저장 워커와 같다).
    # 같이 꺼낸 메시지 중 읽히는 것은 그대로 처리하고 지운다.
    assert [entry.body for entry in manual.entries] == ['{"version": 1, "kind": "watchdog"}']
    assert handler.handled == [ManualControlJob(command_id=SECOND)]
    assert any(getattr(r, "_obs", {}).get("event") == "control_job_invalid" for r in caplog.records)
