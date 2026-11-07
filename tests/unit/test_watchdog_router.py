"""`WatchdogJobRouter` — 와치독 작업 한 건에 점검을 차례로 돌린다.

점검마다 예외를 가둔다. 점검이 실패해도 작업은 끝낸 것으로 친다 — 1분 뒤 다음 작업이 같은 점검을 다시 돈다.
"""

import logging
from datetime import UTC, datetime

import pytest

from app.core.application.control.requeue_unsent_commands_usecase import RequeueUnsentCommandsResult
from app.core.ports.contracts.watchdog_job import WatchdogJob
from app.entrypoints.watchdog.router import WatchdogJobRouter

AT = datetime(2026, 10, 31, 3, 4, tzinfo=UTC)


class _RequeueUnsentCommandsUsecase:
    def __init__(self, *, fails: bool = False) -> None:
        self.fails = fails
        self.ats: list[datetime] = []

    async def execute(self, *, at: datetime) -> RequeueUnsentCommandsResult:
        self.ats.append(at)
        if self.fails:
            raise RuntimeError("db down")
        return RequeueUnsentCommandsResult(found=0, requeued=0, skipped_one_shot=0, skipped_expired=0)


@pytest.mark.asyncio
async def test_a_watchdog_job_runs_the_requeue_check_at_its_own_time() -> None:
    requeue = _RequeueUnsentCommandsUsecase()

    await WatchdogJobRouter(requeue_unsent_commands_usecase=requeue).handle(WatchdogJob(at=AT))

    assert requeue.ats == [AT]


@pytest.mark.asyncio
async def test_a_failed_check_is_logged_and_not_raised(caplog) -> None:
    router = WatchdogJobRouter(requeue_unsent_commands_usecase=_RequeueUnsentCommandsUsecase(fails=True))

    with caplog.at_level(logging.ERROR):
        await router.handle(WatchdogJob(at=AT))

    [record] = [r for r in caplog.records if getattr(r, "_obs", {}).get("event") == "watchdog_check_failed"]
    assert record._obs["payload"] == {
        "check": "requeue_unsent_commands",
        "at": AT.isoformat(),
        "error_type": "RuntimeError",
    }
