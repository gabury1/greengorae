"""와치독 조립 — 큐 둘 · 저장소 · 다시 넣기 · 내리기 usecase · 작업 라우터 · consumer 를 잇는다.

`build_router` 는 작업 라우터까지, `build` 는 그 라우터에 consumer 루프를 붙인다. 람다
(`lambda_handler.py`)는 꺼내기를 SQS 이벤트 소스 매핑이 하므로 라우터만 받는다.

앱의 조립기(container)를 거치지 않는다. 와치독은 명령 저장소 하나와 큐 둘만 쓰므로 앱의 객체
그래프를 통째로 올릴 까닭이 없다. 발행기는 없다 — 다시 넣은 명령을 보내는 것은 제어 워커다.
생성 인자는 앱 조립과 같다.
"""

from datetime import timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.common.config import Settings
from app.common.tracing import instrument_engine
from app.core.adapters.outbound.device_command_store import build_device_command_repository
from app.core.adapters.outbound.persistence.repositories.postgres_device_command_repository import (
    PostgresDeviceCommandRepository,
)
from app.core.adapters.outbound.queue.sqs_job_queue import SqsJobQueue
from app.core.application.control.drain_settled_commands_usecase import DrainSettledCommandsUsecase
from app.core.application.control.requeue_unsent_commands_usecase import RequeueUnsentCommandsUsecase
from app.core.ports.external.message_queue import MessageQueue
from app.entrypoints.watchdog.consumer import WatchdogJobConsumer
from app.entrypoints.watchdog.router import WatchdogJobRouter


def build(
    settings: Settings,
    *,
    watchdog_check: MessageQueue,
    manual_command: MessageQueue,
) -> WatchdogJobConsumer:
    """와치독 한 벌을 조립한다. DB 에는 아직 붙지 않는다(엔진은 첫 쿼리 때 연결한다).

    Args:
        settings: 프로세스 설정.
        watchdog_check: 와치독 큐. 운영은 `SqsMessageQueue`, 테스트는 `FakeMessageQueue`.
        manual_command: 수동 명령 큐. 안 나간 명령을 다시 넣는다.
    """
    router = build_router(settings, manual_command=manual_command)
    return WatchdogJobConsumer(
        watchdog_check=watchdog_check,
        handle=router.handle,
        receive_max=settings.watchdog_receive_max,
        wait_seconds=settings.watchdog_wait_seconds,
    )


def build_router(settings: Settings, *, manual_command: MessageQueue) -> WatchdogJobRouter:
    """작업 라우터까지 조립한다. DB 에는 아직 붙지 않는다(엔진은 첫 쿼리 때 연결한다).

    Args:
        settings: 프로세스 설정.
        manual_command: 수동 명령 큐. 안 나간 명령을 다시 넣는다.
    """
    engine = create_engine(settings.database_url, pool_pre_ping=True)
    instrument_engine(engine)  # 꺼져 있으면 아무것도 안 한다
    session_factory = sessionmaker(engine)
    period = timedelta(seconds=settings.watchdog_interval_seconds)

    device_command_repo = build_device_command_repository(settings, session_factory)
    requeue_unsent_commands_usecase = RequeueUnsentCommandsUsecase(
        device_command_repo,
        job_queue=SqsJobQueue(manual_command=manual_command),
        requeue_after=timedelta(seconds=settings.requeue_after_seconds),
        command_ttl=timedelta(seconds=settings.command_ttl_seconds),
        # 한 통을 놓쳐도 다음 통이 온다. 두 주기보다 오래된 통은 그 사이 다음 통이 이미 왔다.
        max_age=2 * period,
    )
    # 끝난 명령을 DB 로 내리는 일은 진행 중 명령을 캐시에 둘 때만 있다. DB 에 두면 내릴 것이 없다.
    drain_settled_commands_usecase = None
    if settings.command_store == "valkey":
        drain_settled_commands_usecase = DrainSettledCommandsUsecase(
            device_command_repo,
            PostgresDeviceCommandRepository(
                session_factory, command_ttl_seconds=settings.command_ttl_seconds
            ),
            batch=settings.command_drain_batch,
            drain_period=timedelta(seconds=settings.command_drain_seconds),
            interval=timedelta(seconds=settings.command_drain_interval_seconds),
            expire_grace=timedelta(seconds=settings.command_expire_grace_seconds),
        )
    return WatchdogJobRouter(
        requeue_unsent_commands_usecase=requeue_unsent_commands_usecase,
        drain_settled_commands_usecase=drain_settled_commands_usecase,
    )
