"""제어 워커 조립. 수동 · 자동 명령 큐, 작업 라우터, consumer 를 잇는다.

앱의 조립기(container)를 거치지 않는다. 제어 워커가 쓰는 것은 저장소 몇 개와 발행기 하나뿐이라
앱의 객체 그래프를 통째로 올릴 까닭이 없다.
"""

from app.common.config import Settings
from app.core.ports.external.message_queue import MessageQueue
from app.entrypoints.control_worker.consumer import ControlJobConsumer
from app.entrypoints.control_worker.router import ControlJobRouter


def build(
    settings: Settings, *, manual_command: MessageQueue, auto_command: MessageQueue
) -> ControlJobConsumer:
    """제어 워커 한 벌을 조립한다.

    NOTE 작업을 받을 usecase 가 아직 하나도 없다. 꺼낸 작업은 전부 `ControlJobNotHandled` 로 큐에 남았다가
    DLQ 로 간다. 아직은 제어 큐에 넣는 곳도 없다.

    Args:
        settings: 프로세스 설정.
        manual_command: 수동 명령 큐. 운영은 `SqsMessageQueue`, 테스트는 `FakeMessageQueue` 를 쓴다.
        auto_command: 자동 명령 큐.
    """
    router = ControlJobRouter()
    return ControlJobConsumer(
        manual_command=manual_command,
        auto_command=auto_command,
        handle=router.handle,
        receive_max=settings.control_worker_receive_max,
        wait_seconds=settings.control_worker_wait_seconds,
    )
