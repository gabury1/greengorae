"""제어 워커 · 작업 라우터. 큐에서 꺼낸 작업 한 건을 종류에 맞는 usecase 로 넘긴다.

HTTP 라우터가 경로를 보고 usecase 를 고르는 것과 같은 일이다. 명령을 보내는 일은 넘겨받은
usecase 가 하고, 여기서는 종류만 본다.
"""

from typing import Awaitable, Callable, Optional

from app.core.ports.contracts.control_job import (
    ControlJob,
    ManualControlJob,
    ScheduledControlJob,
)

# 작업 한 건을 받아 처리하는 usecase 의 실행 함수.
Route = Callable[[ControlJob], Awaitable[None]]


class ControlJobNotHandled(Exception):
    """이 종류를 받을 곳이 없다. consumer 는 메시지를 지우지 않으므로 작업이 버려지지 않는다."""


class ControlJobRouter:
    """작업 종류를 보고 넘길 곳을 고르기만 한다.

    넘길 곳(usecase 의 실행 함수)은 생성자에서 종류마다 받는다. 받지 않은 종류가 오면
    `ControlJobNotHandled` 를 던진다.
    """

    def __init__(
        self,
        *,
        manual: Optional[Route] = None,
        scheduled: Optional[Route] = None,
    ):
        self.routes: dict[type[ControlJob], Optional[Route]] = {
            ManualControlJob: manual,
            ScheduledControlJob: scheduled,
        }

    async def handle(self, job: ControlJob) -> None:
        """작업을 그 종류를 받는 곳에 넘긴다.

        Raises:
            ControlJobNotHandled: 그 종류를 받는 곳이 아직 없다.
            넘겨받은 쪽이 던진 예외는 그대로 올린다. consumer 가 그 메시지를 지우지 않는다.
        """
        route = self.routes.get(type(job))
        if route is None:
            raise ControlJobNotHandled(job.kind)
        await route(job)
