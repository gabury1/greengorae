"""스케줄러 조립 — 큐 둘 · usecase · 작업 라우터 · consumer 를 잇는다.

앱의 조립기(container)를 거치지 않는다. 스케줄러가 쓰는 것은 큐 둘뿐이라 앱의 객체 그래프를
통째로 올릴 까닭이 없다.
"""

from datetime import timedelta

from app.common.config import Settings
from app.core.adapters.outbound.queue.sqs_job_queue import SqsJobQueue
from app.core.application.control.fan_out_buckets_usecase import FanOutBucketsUsecase
from app.core.ports.external.message_queue import MessageQueue
from app.entrypoints.scheduler.consumer import ScheduleJobConsumer
from app.entrypoints.scheduler.router import ScheduleJobRouter


def build(
    settings: Settings, *, schedule_trigger: MessageQueue, schedule_bucket: MessageQueue
) -> ScheduleJobConsumer:
    """스케줄러 한 벌을 조립한다.

    NOTE 버킷 작업을 받을 usecase 가 아직 없다. 펼친 버킷 작업은 `schedule_bucket` 큐에 남는다.

    Args:
        settings: 프로세스 설정.
        schedule_trigger: 계산 시작 신호 큐. 운영은 `SqsMessageQueue`, 테스트는 `FakeMessageQueue`.
        schedule_bucket: 버킷 작업 큐.
    """
    fan_out_buckets_usecase = FanOutBucketsUsecase(
        SqsJobQueue(schedule_bucket=schedule_bucket),
        # 한 주기가 지난 신호는 다음 신호가 이미 와 있다.
        max_age=timedelta(seconds=settings.zone_schedule_tick_seconds),
    )
    router = ScheduleJobRouter(fan_out_buckets_usecase=fan_out_buckets_usecase)
    return ScheduleJobConsumer(
        schedule_trigger=schedule_trigger,
        schedule_bucket=schedule_bucket,
        handle=router.handle,
        receive_max=settings.scheduler_receive_max,
        wait_seconds=settings.scheduler_wait_seconds,
    )
