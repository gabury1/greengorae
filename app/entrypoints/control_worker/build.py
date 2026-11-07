"""제어 워커 조립. 저장소 · 명령 서비스 · 보내는 usecase · 작업 라우터 · consumer 를 잇는다.

`build_router` 는 작업 라우터까지, `build` 는 그 라우터에 consumer 루프를 붙인다. 람다
(`lambda_handler.py`)는 꺼내기를 SQS 이벤트 소스 매핑이 하므로 라우터만 받는다.

앱의 조립기(container)를 거치지 않는다. 제어 워커가 쓰는 것은 저장소 몇 개와 발행기 하나뿐이라
앱의 객체 그래프를 통째로 올릴 까닭이 없다. 저장소의 생성 인자(임계 설정)는 앱 조립과 같다.
"""

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.common.config import Settings
from app.core.adapters.outbound.persistence.queries.postgres_device_queries import PostgresDeviceQueries
from app.core.adapters.outbound.persistence.queries.postgres_store_queries import PostgresStoreQueries
from app.core.adapters.outbound.persistence.repositories.postgres_device_command_repository import (
    PostgresDeviceCommandRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_hub_repository import PostgresHubRepository
from app.core.adapters.outbound.persistence.repositories.postgres_node_repository import (
    PostgresNodeRepository,
)
from app.core.adapters.outbound.persistence.sqlalchemy_unit_of_work import SqlAlchemyUnitOfWork
from app.core.application.control.send_command_bundle_usecase import SendCommandBundleUsecase
from app.core.application.control.send_command_usecase import SendCommandUsecase
from app.core.domain.services.device.command_service import CommandService
from app.core.domain.services.device.hub_service import HubService
from app.core.ports.external.message_broker import CommandPublisher
from app.core.ports.external.message_queue import MessageQueue
from app.entrypoints.control_worker.consumer import ControlJobConsumer
from app.entrypoints.control_worker.router import ControlJobRouter


def build(
    settings: Settings,
    *,
    manual_command: MessageQueue,
    auto_command: MessageQueue,
    publisher: CommandPublisher,
) -> ControlJobConsumer:
    """제어 워커 한 벌을 조립한다. DB 에는 아직 붙지 않는다(엔진은 첫 쿼리 때 연결한다).

    Args:
        settings: 프로세스 설정.
        manual_command: 수동 명령 큐. 운영은 `SqsMessageQueue`, 테스트는 `FakeMessageQueue` 를 쓴다.
        auto_command: 자동 명령 큐.
        publisher: MQTT 발행기. 연결은 부르는 쪽(`__main__`)이 루프를 도는 동안 열어 둔다.
    """
    router = build_router(settings, publisher=publisher)
    return ControlJobConsumer(
        manual_command=manual_command,
        auto_command=auto_command,
        handle=router.handle,
        receive_max=settings.control_worker_receive_max,
        wait_seconds=settings.control_worker_wait_seconds,
    )


def build_router(settings: Settings, *, publisher: CommandPublisher) -> ControlJobRouter:
    """작업 라우터까지 조립한다. DB 에는 아직 붙지 않는다(엔진은 첫 쿼리 때 연결한다).

    Args:
        settings: 프로세스 설정.
        publisher: MQTT 발행기. 연결되어 있지 않으면 첫 발행 때 붙는다(`MqttPublisher`).
    """
    engine = create_engine(settings.database_url, pool_pre_ping=True)
    session_factory = sessionmaker(engine)

    hub_repo = PostgresHubRepository(
        session_factory,
        hub_offline_threshold_seconds=settings.hub_offline_threshold_seconds,
    )
    node_repo = PostgresNodeRepository(
        session_factory,
        offline_threshold_seconds=settings.device_offline_threshold_seconds,
    )
    hub_service = HubService(
        hub_repository=hub_repo,
        node_repository=node_repo,
        device_queries=PostgresDeviceQueries(
            session_factory,
            offline_threshold_seconds=settings.device_offline_threshold_seconds,
            hub_offline_threshold_seconds=settings.hub_offline_threshold_seconds,
        ),
        store_queries=PostgresStoreQueries(
            session_factory,
            device_offline_threshold_seconds=settings.device_offline_threshold_seconds,
            hub_offline_threshold_seconds=settings.hub_offline_threshold_seconds,
        ),
        unit_of_work=SqlAlchemyUnitOfWork(session_factory),
    )
    command_service = CommandService(
        publisher=publisher, hub_service=hub_service, whitelist_publisher=publisher
    )
    device_command_repo = PostgresDeviceCommandRepository(
        session_factory,
        command_ttl_seconds=settings.command_ttl_seconds,
    )
    return ControlJobRouter(
        send_command_usecase=SendCommandUsecase(
            device_command_repository=device_command_repo,
            hub_repository=hub_repo,
            node_repository=node_repo,
            command_service=command_service,
        ),
        send_command_bundle_usecase=SendCommandBundleUsecase(
            device_command_repository=device_command_repo,
            hub_repository=hub_repo,
            node_repository=node_repo,
            command_service=command_service,
        ),
    )
