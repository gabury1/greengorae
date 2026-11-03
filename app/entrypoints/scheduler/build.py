"""스케줄러 조립 — 큐 둘 · 작업 라우터 · consumer 를 잇는다.

앱의 조립기(container)를 거치지 않는다. 스케줄러가 쓰는 것은 저장소 몇과 큐뿐이라
앱의 객체 그래프를 통째로 올릴 까닭이 없다.
"""

from app.common.config import Settings
from app.core.ports.external.message_queue import MessageQueue
from app.entrypoints.scheduler.consumer import ScheduleJobConsumer
from app.entrypoints.scheduler.router import ScheduleJobRouter


def build(
    settings: Settings, *, schedule_trigger: MessageQueue, schedule_bucket: MessageQueue
) -> ScheduleJobConsumer:
    """스케줄러 한 벌을 조립한다.

    NOTE 라우터가 넘길 곳이 아직 하나도 없다. 꺼낸 작업은 전부 `ScheduleJobNotHandled` 로 남아 DLQ 로 간다.
    버킷으로 펼치는 usecase(`tick`)와 버킷 하나를 계산하는 usecase(`bucket`)가 붙기 전까지는 아무도
    두 큐에 넣지 않는다.

    Args:
        settings: 프로세스 설정.
        schedule_trigger: 계산 시작 신호 큐. 운영은 `SqsMessageQueue`, 테스트는 `FakeMessageQueue`.
        schedule_bucket: 버킷 작업 큐.
    """
    router = ScheduleJobRouter()
    return ScheduleJobConsumer(
        schedule_trigger=schedule_trigger,
        schedule_bucket=schedule_bucket,
        handle=router.handle,
        receive_max=settings.scheduler_receive_max,
        wait_seconds=settings.scheduler_wait_seconds,
    )
