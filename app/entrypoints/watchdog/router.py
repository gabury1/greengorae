"""와치독 · 작업 라우터. 큐에서 꺼낸 와치독 작업 한 건에 점검을 차례로 돌린다.

점검 자체는 넘겨받은 usecase 가 한다. 여기서는 순서와 점검마다 예외를 가두는 것만 한다.
"""

import logging

from app.core.application.control.requeue_unsent_commands_usecase import RequeueUnsentCommandsUsecase
from app.core.ports.contracts.watchdog_job import WatchdogJob

logger = logging.getLogger(__name__)


class WatchdogJobRouter:
    """작업 한 건에 점검을 차례로 돌린다. 2단계 점검은 안 나간 명령 다시 넣기 하나다.

    점검마다 예외를 가둬, 한 점검이 실패해도 다음 점검은 돈다. 점검이 실패해도 작업은 끝낸 것으로
    친다 — 1분 뒤 다음 작업이 같은 점검을 다시 돈다.
    """

    def __init__(self, *, requeue_unsent_commands_usecase: RequeueUnsentCommandsUsecase):
        self.requeue_unsent_commands_usecase = requeue_unsent_commands_usecase

    async def handle(self, job: WatchdogJob) -> None:
        """점검을 차례로 돌린다. 점검이 던진 예외는 로그로만 남기고 올리지 않는다."""
        try:
            await self.requeue_unsent_commands_usecase.execute(at=job.at)
        except Exception as exc:
            logger.error(
                "watchdog check failed: %s",
                exc,
                extra={
                    "_obs": {
                        "event": "watchdog_check_failed",
                        "log_group": "control",
                        "payload": {
                            "check": "requeue_unsent_commands",
                            "at": job.at.isoformat(),
                            "error_type": type(exc).__name__,
                        },
                    }
                },
            )
