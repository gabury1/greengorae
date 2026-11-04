"""스케줄러 · 작업 라우터. 큐에서 꺼낸 작업 한 건을 종류에 맞는 usecase 로 넘긴다.

HTTP 라우터가 경로를 보고 usecase 를 고르는 것과 같은 일이다. 버킷으로 펼치거나 버킷 하나를
계산하는 일은 넘겨받은 usecase 가 하고, 여기서는 종류만 본다.
"""

from app.core.application.control.fan_out_buckets_usecase import FanOutBucketsUsecase
from app.core.ports.contracts.schedule_job import ScheduleJob, ScheduleTriggerJob


class ScheduleJobNotHandled(Exception):
    """이 종류를 받을 usecase 가 없다. consumer 는 메시지를 지우지 않으므로 작업이 버려지지 않는다."""


class ScheduleJobRouter:
    """작업 종류를 보고 usecase 를 고르기만 한다.

    계산 시작 신호(`ScheduleTriggerJob`)는 `FanOutBucketsUsecase` 가 받는다. 버킷 작업(`ScheduleBucketJob`)을
    받을 usecase 는 아직 없어 `ScheduleJobNotHandled` 로 거절한다.
    """

    def __init__(self, *, fan_out_buckets_usecase: FanOutBucketsUsecase):
        self.fan_out_buckets_usecase = fan_out_buckets_usecase

    async def handle(self, job: ScheduleJob) -> None:
        """작업을 그 종류를 받는 usecase 에 넘긴다.

        Raises:
            ScheduleJobNotHandled: 그 종류를 받는 usecase 가 아직 없다.
            usecase 가 던진 예외는 그대로 올린다. consumer 가 그 메시지를 지우지 않는다.
        """
        match job:
            case ScheduleTriggerJob():
                await self.fan_out_buckets_usecase.execute(job)
            case _:
                raise ScheduleJobNotHandled(job.kind)
