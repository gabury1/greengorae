"""저장 워커 조립 — 엔진 · 저장소 · 도메인 서비스 · usecase · 큐 consumer 를 잇는다.

앱의 조립기(container)를 거치지 않는다. 저장 워커가 쓰는 것은 저장소 몇과 서비스 몇뿐이라
앱의 객체그래프를 통째로 올릴 까닭이 없다. 저장소의 생성 인자(임계 설정)는 앱 조립과 같다.
"""

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.common.config import Settings
from app.core.adapters.outbound.persistence.repositories.postgres_aircon_repository import (
    PostgresAirconRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_device_command_repository import (
    PostgresDeviceCommandRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_device_repository import (
    PostgresDeviceRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_hub_repository import PostgresHubRepository
from app.core.adapters.outbound.persistence.repositories.postgres_node_repository import (
    PostgresNodeRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_telemetry_repository import (
    PostgresTelemetryRepository,
)
from app.core.adapters.outbound.persistence.sqlalchemy_unit_of_work import SqlAlchemyUnitOfWork
from app.entrypoints.store_worker.store_report_batch_usecase import StoreReportBatchUsecase
from app.core.domain.services import CommandAckService, DeviceAssignmentService, ReportService
from app.core.domain.services.device.registry_gate_service import RegistryGateService
from app.core.ports.external.message_queue import MessageQueue
from app.entrypoints.store_worker.consumer import SqsReportConsumer


def build(settings: Settings, queue: MessageQueue) -> SqsReportConsumer:
    """저장 워커 한 벌을 조립한다. DB 에는 아직 붙지 않는다(엔진은 첫 쿼리 때 연결한다).

    Args:
        settings: 프로세스 설정.
        queue: 보고 큐. 운영은 `SqsMessageQueue`, 테스트는 `FakeMessageQueue`.
    """
    engine = create_engine(settings.database_url, pool_pre_ping=True)
    session_factory = sessionmaker(engine)
    unit_of_work = SqlAlchemyUnitOfWork(session_factory)

    hub_repo = PostgresHubRepository(
        session_factory,
        hub_offline_threshold_seconds=settings.hub_offline_threshold_seconds,
    )
    node_repo = PostgresNodeRepository(
        session_factory,
        offline_threshold_seconds=settings.device_offline_threshold_seconds,
    )
    device_assignment = DeviceAssignmentService(
        hub_repo, node_repo, RegistryGateService(PostgresDeviceRepository(session_factory))
    )
    telemetry_repo = PostgresTelemetryRepository(engine)
    report_service = ReportService(
        telemetry_repository=telemetry_repo,
        device_assignment=device_assignment,
        aircon_repository=PostgresAirconRepository(session_factory),
        unit_of_work=unit_of_work,
    )
    command_ack_service = CommandAckService(
        device_command_repository=PostgresDeviceCommandRepository(
            session_factory,
            command_ack_ttl_seconds=settings.dashboard_command_ack_ttl_seconds,
        ),
        telemetry_repository=telemetry_repo,
    )
    usecase = StoreReportBatchUsecase(
        report_service=report_service,
        device_assignment=device_assignment,
        hub_repository=hub_repo,
        command_ack_service=command_ack_service,
    )
    return SqsReportConsumer(
        queue,
        usecase,
        receive_max=settings.store_worker_receive_max,
        wait_seconds=settings.store_worker_wait_seconds,
        probe=lambda: _ping(engine),
    )


def _ping(engine) -> None:
    """`SELECT 1` 한 번 — DB 가 멈췄으면 `OperationalError` 가 난다."""
    with engine.connect() as conn:
        conn.execute(text("select 1"))
