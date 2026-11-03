"""같은 프로세스 안에서 `JobQueue` 를 구현하는 어댑터. 큐를 거치지 않고 핸들러를 바로 부른다.

앱이 SQS 작업 큐로 넘어가기 전까지 쓴다. 부르는 쪽의 응답 계약(「접수됨」)은 큐를
쓸 때와 같다.
"""

import logging
from typing import Awaitable, Callable

from app.core.ports.contracts.queue_job import QueueJob
from app.core.ports.external.job_queue import JobQueue

logger = logging.getLogger(__name__)


class InProcessJobQueue(JobQueue):
    def __init__(self, handle: Callable[[QueueJob], Awaitable[None]]):
        # `queue_name` 을 보지 않는다. 작업 종류를 가르는 일은 넘겨받은 `handle`(제어 워커의 `ControlJobRouter` 등)이 한다.
        self.handle = handle

    async def enqueue(self, job: QueueJob) -> None:
        """작업을 바로 핸들러에 넘긴다. 핸들러가 실패해도 예외를 올리지 않는다.

        기록은 이미 커밋돼 있다. 큐에 넣을 때와 마찬가지로 넘긴 뒤의 실패는 부른 쪽이 모르고,
        안 나간 명령은 와치독이 다시 넣는다.
        """
        try:
            await self.handle(job)
        except Exception as exc:
            logger.error(
                "job failed in process: %s",
                exc,
                extra={
                    "_obs": {
                        "event": "control_job_failed",
                        "log_group": "control",
                        "payload": {"queue_name": job.queue_name, "error_type": type(exc).__name__},
                    }
                },
            )
