"""와치독 · 작업 라우터. 큐에서 꺼낸 와치독 작업 한 건에 점검을 차례로 돌린다.

점검 자체는 넘겨받은 usecase 가 한다. 여기서는 순서와 점검마다 예외를 가두는 것만 한다.
"""

import logging
from typing import Awaitable, Callable, Optional

from app.core.application.control.drain_settled_commands_usecase import DrainSettledCommandsUsecase
from app.core.application.control.requeue_unsent_commands_usecase import RequeueUnsentCommandsUsecase
from app.core.ports.contracts.watchdog_job import WatchdogJob

logger = logging.getLogger(__name__)


class WatchdogJobRouter:
    """작업 한 건에 점검을 차례로 돌린다. 점검은 안 나간 명령 다시 넣기, 끝난 명령 DB 로 내리기 순이다.

    내리기는 진행 중 명령을 캐시에 둘 때만 조립한다(`postgres` 면 없다). 점검마다 예외를 가둬, 한 점검이 실패해도 다음 점검은 돈다. 점검이 실패해도 작업은 끝낸 것으로
    친다 — 1분 뒤 다음 작업이 같은 점검을 다시 돈다.
    """

    def __init__(
        self,
        *,
        requeue_unsent_commands_usecase: RequeueUnsentCommandsUsecase,
        drain_settled_commands_usecase: Optional[DrainSettledCommandsUsecase] = None,
    ):
        self.requeue_unsent_commands_usecase = requeue_unsent_commands_usecase
        self.drain_settled_commands_usecase = drain_settled_commands_usecase

    async def handle(self, job: WatchdogJob) -> None:
        """점검을 차례로 돌린다. 점검이 던진 예외는 로그로만 남기고 올리지 않는다."""
        await self._run("requeue_unsent_commands", self.requeue_unsent_commands_usecase.execute, job)
        if self.drain_settled_commands_usecase is not None:
            await self._run("drain_settled_commands", self.drain_settled_commands_usecase.execute, job)

    async def _run(self, check: str, execute: Callable[..., Awaitable[object]], job: WatchdogJob) -> None:
        try:
            await execute(at=job.at)
        except Exception as exc:
            logger.error(
                "watchdog check failed: %s",
                exc,
                extra={
                    "_obs": {
                        "event": "watchdog_check_failed",
                        "log_group": "control",
                        "payload": {
                            "check": check,
                            "at": job.at.isoformat(),
                            "error_type": type(exc).__name__,
                        },
                    }
                },
            )
