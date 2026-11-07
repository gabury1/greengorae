"""스케줄러 · 작업 라우터. 큐에서 꺼낸 작업 한 건을 종류에 맞는 usecase 로 넘긴다.

HTTP 라우터가 경로를 보고 usecase 를 고르는 것과 같은 일이다. 버킷으로 펼치거나 버킷 하나를
계산하는 일은 넘겨받은 usecase 가 하고, 여기서는 종류만 본다.
"""

import logging

from app.core.application.control.dispatch_zone_schedule_usecase import DispatchZoneScheduleUsecase
from app.core.application.control.fan_out_buckets_usecase import FanOutBucketsUsecase
from app.core.ports.contracts.schedule_job import ScheduleBucketJob, ScheduleJob, ScheduleTriggerJob

logger = logging.getLogger(__name__)


class ScheduleJobNotHandled(Exception):
    """이 종류를 받을 usecase 가 없다. consumer 는 메시지를 지우지 않으므로 작업이 버려지지 않는다."""


class ScheduleJobRouter:
    """작업 종류를 보고 usecase 를 고르기만 한다.

    계산 시작 신호(`ScheduleTriggerJob`)는 `FanOutBucketsUsecase` 가, 버킷 작업(`ScheduleBucketJob`)은
    `DispatchZoneScheduleUsecase` 가 받는다. 버킷 하나가 한 일은 관측 로그 한 줄로 남긴다.
    """

    def __init__(
        self,
        *,
        fan_out_buckets_usecase: FanOutBucketsUsecase,
        dispatch_zone_schedule_usecase: DispatchZoneScheduleUsecase,
    ):
        self.fan_out_buckets_usecase = fan_out_buckets_usecase
        self.dispatch_zone_schedule_usecase = dispatch_zone_schedule_usecase

    async def handle(self, job: ScheduleJob) -> None:
        """작업을 그 종류를 받는 usecase 에 넘긴다.

        Raises:
            ScheduleJobNotHandled: 그 종류를 받는 usecase 가 없다.
            usecase 가 던진 예외는 그대로 올린다. consumer 가 그 메시지를 지우지 않는다.
        """
        match job:
            case ScheduleTriggerJob():
                await self.fan_out_buckets_usecase.execute(job)
            case ScheduleBucketJob():
                result = await self.dispatch_zone_schedule_usecase.execute_bucket(
                    k=job.k, buckets=job.buckets, tick_at=job.tick_at
                )
                logger.info(
                    "존 시간표 틱 완료",
                    extra={
                        "_obs": {
                            "event": "zone_schedule_tick_complete",
                            "log_group": "control",
                            "payload": {
                                "tick_at": job.tick_at.isoformat(),
                                "k": job.k,
                                "buckets": job.buckets,
                                "zones_examined": result.zones_examined,
                                "zones_dispatched": result.zones_dispatched,
                                "zones_skipped_manual": result.zones_skipped_manual,
                                "stores_skipped_closed": result.stores_skipped_closed,
                                "rule_no_reading": result.rule_no_reading,
                                "commands_recorded": result.commands_recorded,
                                "commands_requeued": result.commands_requeued,
                                "commands_skipped_existing": result.commands_skipped_existing,
                                "commands_record_failed": result.commands_record_failed,
                                "aircons_unreachable": result.aircons_unreachable,
                            },
                        }
                    },
                )
            case _:
                raise ScheduleJobNotHandled(getattr(job, "kind", type(job).__name__))
