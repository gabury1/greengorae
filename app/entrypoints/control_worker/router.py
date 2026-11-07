"""제어 워커 · 작업 라우터. 큐에서 꺼낸 작업 한 건을 종류에 맞는 usecase 로 넘긴다.

HTTP 라우터가 경로를 보고 usecase 를 고르는 것과 같은 일이다. 명령을 보내는 일은 넘겨받은
usecase 가 하고, 여기서는 종류만 본다.
"""

from app.core.application.control.send_command_bundle_usecase import SendCommandBundleUsecase
from app.core.application.control.send_command_usecase import SendCommandUsecase
from app.core.ports.contracts.control_job import ControlJob, ManualControlJob, ScheduledControlJob


class ControlJobNotHandled(Exception):
    """이 종류를 받을 usecase 가 없다. consumer 는 메시지를 지우지 않으므로 작업이 버려지지 않는다."""


class ControlJobRouter:
    """작업 종류를 보고 usecase 를 고르기만 한다.

    수동 작업(`ManualControlJob`)은 `SendCommandUsecase`, 자동 묶음(`ScheduledControlJob`)은
    `SendCommandBundleUsecase` 가 받는다.
    """

    def __init__(
        self,
        *,
        send_command_usecase: SendCommandUsecase,
        send_command_bundle_usecase: SendCommandBundleUsecase,
    ):
        self.send_command_usecase = send_command_usecase
        self.send_command_bundle_usecase = send_command_bundle_usecase

    async def handle(self, job: ControlJob) -> None:
        """작업을 그 종류를 받는 usecase 에 넘긴다.

        Raises:
            ControlJobNotHandled: 그 종류를 받는 usecase 가 아직 없다.
            usecase 가 던진 예외는 그대로 올린다. consumer 가 그 메시지를 지우지 않는다.
        """
        match job:
            case ManualControlJob():
                await self.send_command_usecase.execute(job.command_id)
            case ScheduledControlJob():
                await self.send_command_bundle_usecase.execute(job.command_ids)
            case _:
                raise ControlJobNotHandled(job.kind)
