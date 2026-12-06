"""common · Container — 프로세스 기동 시 앱 객체 그래프를 한 번 조립하는 루트."""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.common.clock import utc_now

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.common.config import Settings
from app.core.adapters.inbound.mqtt_subscriber import MqttSubscriber
from app.core.adapters.inbound.watchdog_tick import WatchdogTick
from app.core.adapters.inbound.zone_schedule_tick import ZoneScheduleTick
from app.core.adapters.outbound.auth.jwt_auth_token_service import JwtAuthTokenService
from app.core.adapters.outbound.cache.in_memory_cache import InMemoryCache
from app.core.adapters.outbound.cache.valkey_cache import ValkeyCache
from app.core.adapters.outbound.messaging.mqtt_publisher import MqttPublisher
from app.core.adapters.outbound.queue.in_process_job_queue import InProcessJobQueue
from app.core.adapters.outbound.queue.sqs_job_queue import SqsJobQueue
from app.core.adapters.outbound.queue.sqs_message_queue import SqsMessageQueue, make_sqs_client
from app.core.adapters.outbound.auth.oauth_social_provider_verifier import OAuthSocialProviderVerifier
from app.core.adapters.outbound.persistence.sqlalchemy_unit_of_work import (
    SqlAlchemyUnitOfWork,
)
from app.core.adapters.outbound.persistence.repositories.postgres_aircon_repository import (
    PostgresAirconRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_device_repository import (
    PostgresDeviceRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_hub_repository import PostgresHubRepository
from app.core.adapters.outbound.persistence.repositories.postgres_node_repository import (
    PostgresNodeRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_membership_repository import (
    PostgresMembershipRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_store_invitation_repository import (
    PostgresStoreInvitationRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_work_order_repository import (
    PostgresWorkOrderRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_refresh_token_repository import (
    PostgresRefreshTokenRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_zone_repository import (
    PostgresZoneRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_zone_schedule_repository import (
    PostgresZoneScheduleRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_zone_operation_mode_repository import (
    PostgresZoneOperationModeRepository,
)
from app.core.adapters.outbound.persistence.queries.postgres_zone_queries import PostgresZoneQueries
from app.core.adapters.outbound.persistence.queries.postgres_zone_mode_queries import (
    PostgresZoneModeQueries,
)
from app.core.adapters.outbound.persistence.queries.postgres_zone_schedule_queries import (
    PostgresZoneScheduleQueries,
)
from app.core.adapters.outbound.persistence.queries.postgres_reading_series_queries import (
    PostgresReadingSeriesQueries,
)
from app.core.domain.services.store_business_hours_service import StoreBusinessHoursService
from app.core.domain.services.zone.zone_schedule_feedback_service import ZoneScheduleFeedbackService
from app.core.domain.services.zone.zone_schedule_rule_judgement_service import (
    ZoneScheduleRuleJudgementService,
)
from app.core.domain.services.zone.zone_mode_service import ZoneModeService
from app.core.domain.services.zone.zone_schedule_service import ZoneScheduleService
from app.core.domain.services.zone.zone_schedule_edit_service import ZoneScheduleEditService
from app.core.domain.services.zone.zone_temperature_service import ZoneTemperatureService
from app.core.adapters.outbound.persistence.repositories.postgres_zone_schedule_change_repository import (
    PostgresZoneScheduleChangeRepository,
)
from app.core.adapters.outbound.persistence.queries.postgres_zone_schedule_change_queries import (
    PostgresZoneScheduleChangeQueries,
)
from app.core.domain.services.auth.session_token_service import SessionTokenService
from app.core.domain.services.zone.zone_service import ZoneService
from app.core.domain.services.membership.membership_grant_service import MembershipGrantService
from app.core.domain.services.membership.store_invitation_issue_service import (
    StoreInvitationIssueService,
)
from app.core.adapters.outbound.persistence import dev_seed
from app.core.adapters.outbound.persistence.repositories.postgres_member_repository import (
    PostgresMemberRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_admin_auth_repository import (
    PostgresAdminAuthRepository,
)
from app.core.adapters.outbound.persistence.queries.postgres_control_aircon_queries import (
    PostgresControlAirconQueries,
)
from app.core.adapters.outbound.persistence.repositories.postgres_feedback_repository import (
    PostgresFeedbackRepository,
)
from app.core.adapters.outbound.persistence.queries.postgres_insights_queries import PostgresInsightsQueries
from app.core.adapters.outbound.device_command_store import build_device_command_repository
from app.core.adapters.outbound.persistence.repositories.postgres_device_command_repository import (
    PostgresDeviceCommandRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_control_policy_repository import (
    PostgresControlPolicyRepository,
)
from app.core.adapters.outbound.persistence.postgres_schema_readiness import PostgresSchemaReadiness
from app.core.adapters.outbound.persistence.repositories.postgres_store_repository import (
    PostgresStoreRepository,
)
from app.core.adapters.outbound.persistence.queries.postgres_member_queries import PostgresMemberQueries
from app.core.adapters.outbound.persistence.queries.postgres_membership_queries import (
    PostgresMembershipQueries,
)
from app.core.adapters.outbound.persistence.queries.postgres_session_queries import PostgresSessionQueries
from app.core.adapters.outbound.persistence.queries.postgres_device_command_queries import (
    PostgresDeviceCommandQueries,
)
from app.core.adapters.outbound.persistence.queries.postgres_device_queries import PostgresDeviceQueries
from app.core.adapters.outbound.persistence.queries.postgres_feedback_queries import PostgresFeedbackQueries
from app.core.adapters.outbound.persistence.queries.postgres_store_queries import PostgresStoreQueries
from app.core.adapters.outbound.persistence.queries.postgres_work_order_queries import (
    PostgresWorkOrderQueries,
)
from app.core.adapters.outbound.persistence.repositories.postgres_telemetry_repository import (
    PostgresTelemetryRepository,
)
from app.core.adapters.outbound.auth.not_configured_dashboard_token_verifier import (
    NotConfiguredAdminTokenVerifier,
)
from app.core.adapters.outbound.auth.supabase_dashboard_token_verifier import SupabaseAdminTokenVerifier
from app.core.application.control.send_command_usecase import SendCommandUsecase
from app.core.application.control.send_command_bundle_usecase import SendCommandBundleUsecase
from app.core.application.device.commands.send_device_setting_usecase import SendDeviceSettingUsecase
from app.core.application.device.queries.get_hub_command_logs_usecase import GetHubCommandLogsUsecase
from app.core.domain.services.device.command_number_service import CommandNumberService
from app.core.domain.services.device.command_dispatch_service import CommandDispatchService
from app.entrypoints.control_worker.router import ControlJobRouter
from app.entrypoints.scheduler.router import ScheduleJobRouter
from app.entrypoints.watchdog.router import WatchdogJobRouter
from app.core.application.control.fan_out_buckets_usecase import FanOutBucketsUsecase
from app.core.application.control.requeue_unsent_commands_usecase import RequeueUnsentCommandsUsecase
from app.core.ports.contracts.queue_job import QueueJob
from app.core.ports.contracts.schedule_job import ScheduleJob
from app.core.ports.contracts.watchdog_job import WatchdogJob
from app.core.ports.external.job_queue import JobQueue
from app.core.application import (
    ArchiveMembershipUsecase,
    CheckDatabaseReadinessUsecase,
    CreateMembershipUsecase,
    CreateFeedbackUsecase,
    CancelWorkOrderUsecase,
    CompleteWorkOrderUsecase,
    CreateWorkOrderUsecase,
    DevAuthTokenUsecase,
    AssignHubUsecase,
    CreateAirconUsecase,
    CreateStoreInvitationUsecase,
    DeleteAirconUsecase,
    GetAirconDetailUsecase,
    GetCommandsLogsUsecase,
    GetControlStatusUsecase,
    ResolveMobileSessionUsecase,
    GetMemberUsecase,
    GetHubDetailUsecase,
    GetSensorReadingLogsUsecase,
    GetRecentEventsUsecase,
    JoinStoreUsecase,
    ListAirconsWithNodesUsecase,
    DeleteDeviceUsecase,
    ListDevicesUsecase,
    ListMembershipsUsecase,
    ListMembersUsecase,
    ListHubsUsecase,
    ListUnassignedHubsUsecase,
    ListUnassignedNodesUsecase,
    ListWorkOrdersUsecase,
    GetWorkOrderDetailUsecase,
    LogoutUsecase,
    DispatchZoneScheduleUsecase,
    ManualControlUsecase,
    PairNodesWithAirconUsecase,
    RefreshTokenUsecase,
    RegisterDeviceUsecase,
    RestoreDeviceUsecase,
    RetireDeviceUsecase,
    RevokeStoreInvitationUsecase,
    SocialLoginUsecase,
    SuspendMemberUsecase,
    TransferStoreOwnerUsecase,
    UnassignHubUsecase,
    UnpairNodeFromAirconUsecase,
    PlaceNodeOnHubUsecase,
    UnplaceNodeFromHubUsecase,
    SyncHubWhitelistUsecase,
    GetHubWhitelistUsecase,
    UpdateAirconUsecase,
    AssignAirconToZoneUsecase,
    CreateZoneUsecase,
    DeleteZoneUsecase,
    DetachAirconFromZoneUsecase,
    ExpandFeedbackUsecase,
    GetZoneDetailUsecase,
    GetZoneReadingsUsecase,
    GetZoneScheduleUsecase,
    GetZoneSetpointHistoryUsecase,
    ListZoneScheduleChangesUsecase,
    ListZonesUsecase,
    SaveZoneScheduleUsecase,
    SetZoneOperationModeUsecase,
    UpdateZoneUsecase,
    UpdateDeviceUsecase,
    UpdateMembershipUsecase,
    UpdateMemberUsecase,
    ResolveDashboardSessionUsecase,
)
from app.core.application.store import (
    CreateStoreUsecase,
    GetMobileHomeUsecase,
    GetStoreSettingsUsecase,
    GetStoreDetailUsecase,
    GetStoreScheduleUsecase,
    ListStoresUsecase,
    SaveStoreScheduleUsecase,
    UpdateStoreBusinessHoursUsecase,
    UpdateStoreTemperatureRangeUsecase,
)
from app.core.domain.services.device.pairing_service import PairingService
from app.core.domain.services.device.registry_gate_service import RegistryGateService
from app.core.domain.services.device.hub_whitelist_service import HubWhitelistService
from app.core.domain.services.device.node_placement_service import NodePlacementService
from app.core.domain.services.auth.session_gate_service import SessionGateService
from app.core.domain.services.membership.membership_rules_service import MembershipRulesService
from app.core.domain.services import (
    AirconService,
    CommandAckService,
    CommandService,
    DeviceAssignmentService,
    DeviceRegistrationService,
    HubService,
    NodeService,
    ReportService,
    SavingsEstimateService,
)


_container_logger = logging.getLogger(__name__)


def _record_hub_whitelist_report(
    hub_repo: PostgresHubRepository,
    command_ack_service: CommandAckService,
    *,
    hub_mac: str,
    report: dict,
    observed_at: datetime,
) -> None:
    """MQTT 구독자의 `on_hub_whitelist_report` 콜백 — MAC→Hub 조회 뒤 원문을 저장한다.

    화이트리스트 메시지에는 ACK 가 없어, 저장한 뒤 보고의 확정 revision 으로 그 허브의
    화이트리스트 명령을 끝낸다. 저장 워커(`store_report_batch_usecase.py`)와 같은 차례다.

    `HubRepository.record_whitelist_report` 는 `hub_id` 로 찾는데 보고는 MAC 으로
    온다(허브가 자기 신원을 아는 유일한 방법). 모듈 함수로 뽑아 둔 이유는 이 배선이
    실제로 꽂혔는지를 컨테이너 조립 테스트가 직접 부를 수 있게 하려는 것이다.

    허브가 대장에 없으면(`find_by` 가 `None`) 조용히 버린다 — 그 허브의 `hub_status`
    자체가 `on_hub_status` 로 이미 자동 등록을 거쳤을 것이므로 정상 경로에서는 도달하지
    않는다. 그래도 순서가 뒤집히는 경합(보고가 첫 hub_status 보다 먼저 처리되는 것)에
    대비해 존재를 다시 확인한다 — 없는 hub_id 로 부르면 `record_whitelist_report` 는
    0행 UPDATE 로 조용히 끝나지만(그 포트 docstring), 그 전에 조회가 없으니 그 사실도
    확인할 수 없어 여기서 먼저 가른다.
    """
    hub = hub_repo.find_by(mac_address=hub_mac)
    if hub is None:
        return
    hub_repo.record_whitelist_report(hub_id=hub.id, report=report, observed_at=observed_at)
    command_ack_service.process_whitelist_report(hub.id, report, now=observed_at)


@dataclass
class AppContainer:
    # 조립 완료물의 정적 목록. 여기 선언 타입은 되도록 포트/서비스 추상을 향하고
    # (예: store_repo는 StoreRepository 포트 타입), 구체 주입은 build 함수가 담당한다.
    settings: Settings
    # 프로세스 단일 엔진 그 자체 — schema_readiness·session_factory가 재사용하는 것과 같은 객체.
    # lifespan이 종료 시 이 필드로 dispose()해 커넥션 풀을 회수한다.
    engine: Engine
    schema_readiness: PostgresSchemaReadiness
    # 트랜잭션 경계 포트의 구현체. 여러 저장소 호출을 한 덩어리로 묶고 싶은 자리가
    # 주입받는다 — 블록 안의 저장소는 `write_tx` 를 거쳐 이 세션에 합류한다.
    # NOTE `PostgresTelemetryRepository` 는 `engine.begin()`(Core) 이라 합류하지 않는다.
    unit_of_work: SqlAlchemyUnitOfWork
    # 앱 안 MQTT 를 끄면(`app_mqtt_enabled`) 둘 다 None 이다. 보고는 수신 워커가 받는다.
    publisher: MqttPublisher | None
    subscriber: MqttSubscriber | None
    # 벽시계 경계마다 계산 시작 신호를 넣는 구동 어댑터. `subscriber` 와 같은 이유로
    # 필드다 — lifespan 이 컨테이너 밖에서 `run()` 을 태스크로 띄운다.
    zone_schedule_tick: ZoneScheduleTick
    # 앱 안 작업 큐가 스케줄 작업(신호 · 버킷)을 넘기는 곳. 스케줄러 워커와 같은 라우터다.
    # SQS 작업 큐(`app_job_queue="sqs"`)면 None 이다 — 스케줄 · 와치독 작업은 워커가 처리한다.
    schedule_job_router: ScheduleJobRouter | None
    watchdog_tick: WatchdogTick
    watchdog_job_router: WatchdogJobRouter | None
    report_service: ReportService
    social_login_usecase: SocialLoginUsecase
    dev_auth_token_usecase: DevAuthTokenUsecase
    join_store_usecase: JoinStoreUsecase
    refresh_token_usecase: RefreshTokenUsecase
    logout_usecase: LogoutUsecase
    resolve_mobile_session_usecase: ResolveMobileSessionUsecase
    get_mobile_home_usecase: GetMobileHomeUsecase
    create_feedback_usecase: CreateFeedbackUsecase
    get_recent_events_usecase: GetRecentEventsUsecase
    get_mobile_settings_usecase: GetStoreSettingsUsecase
    update_mobile_business_hours_usecase: UpdateStoreBusinessHoursUsecase
    update_mobile_temperature_range_usecase: UpdateStoreTemperatureRangeUsecase
    list_dashboard_stores_usecase: ListStoresUsecase
    get_dashboard_store_detail_usecase: GetStoreDetailUsecase
    get_dashboard_sensor_reading_logs_usecase: GetSensorReadingLogsUsecase
    get_dashboard_commands_logs_usecase: GetCommandsLogsUsecase
    manual_control_usecase: ManualControlUsecase
    resolve_dashboard_session_usecase: ResolveDashboardSessionUsecase
    list_dashboard_users_usecase: ListMembersUsecase
    get_dashboard_user_usecase: GetMemberUsecase
    update_dashboard_user_usecase: UpdateMemberUsecase
    suspend_dashboard_user_usecase: SuspendMemberUsecase
    list_dashboard_memberships_usecase: ListMembershipsUsecase
    create_dashboard_membership_usecase: CreateMembershipUsecase
    update_dashboard_membership_usecase: UpdateMembershipUsecase
    archive_dashboard_membership_usecase: ArchiveMembershipUsecase
    transfer_store_owner_usecase: TransferStoreOwnerUsecase
    register_device_usecase: RegisterDeviceUsecase
    list_devices_usecase: ListDevicesUsecase
    update_device_usecase: UpdateDeviceUsecase
    delete_device_usecase: DeleteDeviceUsecase
    retire_device_usecase: RetireDeviceUsecase
    restore_device_usecase: RestoreDeviceUsecase
    create_aircon_usecase: CreateAirconUsecase
    create_store_invitation_usecase: CreateStoreInvitationUsecase
    revoke_store_invitation_usecase: RevokeStoreInvitationUsecase
    list_aircons_with_nodes_usecase: ListAirconsWithNodesUsecase
    get_aircon_detail_usecase: GetAirconDetailUsecase
    delete_aircon_usecase: DeleteAirconUsecase
    pair_nodes_with_aircon_usecase: PairNodesWithAirconUsecase
    unpair_node_from_aircon_usecase: UnpairNodeFromAirconUsecase
    update_aircon_usecase: UpdateAirconUsecase
    create_zone_usecase: CreateZoneUsecase
    list_zones_usecase: ListZonesUsecase
    get_zone_detail_usecase: GetZoneDetailUsecase
    update_zone_usecase: UpdateZoneUsecase
    delete_zone_usecase: DeleteZoneUsecase
    assign_aircon_to_zone_usecase: AssignAirconToZoneUsecase
    detach_aircon_from_zone_usecase: DetachAirconFromZoneUsecase
    get_zone_schedule_usecase: GetZoneScheduleUsecase
    get_zone_readings_usecase: GetZoneReadingsUsecase
    get_zone_setpoint_history_usecase: GetZoneSetpointHistoryUsecase
    save_zone_schedule_usecase: SaveZoneScheduleUsecase
    set_zone_operation_mode_usecase: SetZoneOperationModeUsecase
    expand_feedback_usecase: ExpandFeedbackUsecase
    list_zone_schedule_changes_usecase: ListZoneScheduleChangesUsecase
    list_hubs_usecase: ListHubsUsecase
    assign_hub_usecase: AssignHubUsecase
    get_hub_detail_usecase: GetHubDetailUsecase
    unassign_hub_usecase: UnassignHubUsecase
    list_unassigned_nodes_usecase: ListUnassignedNodesUsecase
    list_unassigned_hubs_usecase: ListUnassignedHubsUsecase
    place_node_on_hub_usecase: PlaceNodeOnHubUsecase
    unplace_node_from_hub_usecase: UnplaceNodeFromHubUsecase
    sync_hub_whitelist_usecase: SyncHubWhitelistUsecase
    get_hub_whitelist_usecase: GetHubWhitelistUsecase
    create_work_order_usecase: CreateWorkOrderUsecase
    list_work_orders_usecase: ListWorkOrdersUsecase
    get_work_order_detail_usecase: GetWorkOrderDetailUsecase
    complete_work_order_usecase: CompleteWorkOrderUsecase
    cancel_work_order_usecase: CancelWorkOrderUsecase
    send_device_setting_usecase: SendDeviceSettingUsecase
    get_hub_command_logs_usecase: GetHubCommandLogsUsecase
    api_key: str | None
    get_store_schedule_usecase: GetStoreScheduleUsecase
    save_store_schedule_usecase: SaveStoreScheduleUsecase
    get_control_status_usecase: GetControlStatusUsecase
    create_store_usecase: CreateStoreUsecase
    # 로드 밸런서 헬스 체크가 부른다. DB 에 `SELECT 1` 이 시간 안에 닿는지만 본다.
    check_database_readiness_usecase: CheckDatabaseReadinessUsecase


def _check_job_queue_settings(settings: Settings) -> None:
    """작업 큐 · 앱 안 MQTT 설정의 조합을 조립 전에 잰다. 맞지 않으면 무엇이 빠졌는지 담아 ValueError."""
    if settings.app_job_queue == "in_process":
        if not settings.app_mqtt_enabled:
            # 같은 프로세스 큐는 앱이 명령을 직접 보낸다. 발행기가 없으면 기록한 명령이 나갈 길이 없다.
            raise ValueError(
                "TEMPIO_APP_JOB_QUEUE=in_process 는 앱이 명령을 직접 보내므로 "
                "TEMPIO_APP_MQTT_ENABLED=false 와 같이 쓸 수 없다"
            )
        return
    required = [("TEMPIO_MANUAL_COMMAND_QUEUE_URL", settings.manual_command_queue_url)]
    if settings.embedded_tick_scheduler:
        required += [
            ("TEMPIO_SCHEDULE_TRIGGER_QUEUE_URL", settings.schedule_trigger_queue_url),
            ("TEMPIO_WATCHDOG_CHECK_QUEUE_URL", settings.watchdog_check_queue_url),
        ]
    missing = [name for name, url in required if not url]
    if missing:
        raise ValueError(f"TEMPIO_APP_JOB_QUEUE=sqs 인데 큐 URL 이 비어 있다: {', '.join(missing)}")


def _build_sqs_job_queue(settings: Settings) -> SqsJobQueue:
    """앱이 넣는 큐만 쥔 SQS 작업 큐. 수동 명령 큐는 늘, 신호 · 점검 큐는 앱 안 틱이 켜졌을 때만.

    자동 명령 · 버킷 큐는 쥐지 않는다. 그 둘은 스케줄러가 넣는다.
    """
    # 넣기만 하므로 읽기 상한은 기본(짧게 실패)이다.
    client = make_sqs_client(endpoint_url=settings.sqs_endpoint_url, region=settings.aws_region)

    def queue(url: str) -> SqsMessageQueue:
        return SqsMessageQueue(client=client, queue_url=url)

    ticks = settings.embedded_tick_scheduler
    return SqsJobQueue(
        manual_command=queue(settings.manual_command_queue_url),
        schedule_trigger=queue(settings.schedule_trigger_queue_url) if ticks else None,
        watchdog_check=queue(settings.watchdog_check_queue_url) if ticks else None,
    )


def build_app_container(settings: Settings) -> AppContainer:
    _check_job_queue_settings(settings)
    engine = create_engine(settings.database_url, pool_pre_ping=True)
    # 기동 때 스키마를 훑는 프로브이자, 헬스 체크가 DB 에 닿아 보는 창구다(`ping`).
    schema_readiness = PostgresSchemaReadiness(
        engine, ping_timeout_seconds=settings.readiness_timeout_seconds
    )
    try:
        # DB 연결/스키마를 배선 초기에 강제 검증 — 기동 시 실패를 크래시로 드러내
        # 반쪽짜리 컨테이너로 요청을 받다 뒤늦게 터지는 상황을 막는다(fail-fast).
        schema_readiness.verify_ready()
    except Exception:
        _container_logger.exception(
            "app container build failed",
            extra={
                "_obs": {
                    "event": "app_container_build_failed",
                    "log_group": "system",
                    "payload": {"component": "schema_readiness.verify_ready"},
                }
            },
        )
        raise
    # telemetry(public.sensor_readings) 전용 저장소 —
    # 같은 프로세스 단일 엔진을 재사용한다(위 schema_readiness와 별개 자원 아님).
    # 리딩 저장(`create`)은 보고 한 건의 트랜잭션(`ReportService` 의 UnitOfWork)에 합류한다.
    telemetry_repository = PostgresTelemetryRepository(engine)
    # ORM(Session) 기반 저장소는 sessionmaker 를 주입받는다. 별도 엔진을 또 만들지
    # 않고 위에서 만든 프로세스 단일 엔진을 재사용해 sessionmaker 하나를 만든다 —
    # 아래 모든 session_factory 기반 저장소가 이 팩토리를 공유한다.
    session_factory = sessionmaker(engine)
    # 같은 sessionmaker 를 쓴다 — UnitOfWork 가 여는 세션과 저장소가 여는 세션이
    # 같은 종류여야 합류가 성립한다.
    unit_of_work = SqlAlchemyUnitOfWork(session_factory)
    # device_commands(수동 · 틱 · 설정 명령 기록·ACK 갱신·명령 로그 조회) 전용 저장소 — 원자적
    # 트랜잭션 경계가 필요한 CRUD라 다른 session_factory 저장소와 동형이다.
    # 진행 중 명령은 설정이 고른 저장소에, 끝난 명령의 로그 조회 · 번호 시드는 늘 Postgres 에 둔다.
    device_command_repo = build_device_command_repository(settings, session_factory)
    device_command_log_repo = PostgresDeviceCommandRepository(
        session_factory,
        command_ttl_seconds=settings.command_ttl_seconds,
    )
    publisher: MqttPublisher | None = None
    subscriber: MqttSubscriber | None = None
    if settings.app_mqtt_enabled:
        publisher = MqttPublisher(settings.mqtt_broker_host, settings.mqtt_broker_port)
        subscriber = MqttSubscriber(settings.mqtt_broker_host, settings.mqtt_broker_port)
    # 오프라인 임계는 실제로 그 엔티티를 세우는 저장소에만 넘긴다 — 허브는 허브 임계,
    # 노드는 노드 임계, 에어컨은 둘 다 안 쓴다(`to_aircon` 에 임계 인자가 없다).
    # 안 쓰는 인자를 넘기면 여기서 TypeError 로 터진다(PostgresStoreRepository 때 실제로 겪었다).
    aircon_repo = PostgresAirconRepository(session_factory)
    # 물건(대장) 저장소 — 배치 저장소 셋(aircon·hub·node)과 달리 오프라인 임계를 안 받는다.
    # `devices` 에 `last_seen_at` 이 없어 세우는 엔티티에 그 판정이 아예 없다.
    # 소비자는 `DeviceRegistrationService`(아래) 하나다 — 대장 등록이 이 저장소의 첫 창구다.
    # 목록은 여기로 안 온다: 배치·매장을 조인한 투영이라 조회 쪽(`device_queries`)이 진다.
    # `AppContainer` 필드가 아닌 것은 이 레포에서 저장소가 전부 지역변수로만 살고
    # 유즈케이스·도메인 서비스에 주입된 뒤 사라지기 때문이다.
    device_repo = PostgresDeviceRepository(session_factory)
    hub_repo = PostgresHubRepository(
        session_factory,
        hub_offline_threshold_seconds=settings.hub_offline_threshold_seconds,
    )
    node_repo = PostgresNodeRepository(
        session_factory,
        offline_threshold_seconds=settings.device_offline_threshold_seconds,
    )
    # 정본은 session_factory 하나만 받는다 — 오프라인 임계는 전부 조회 쪽 판정에만
    # 쓰여 PostgresStoreQueries 가 받는다(아래 store_queries 참조).
    store_repo = PostgresStoreRepository(session_factory)
    # 매장 대표 제어정책(control_policies)의 쓰기는 별도 포트다 — 한 저장소가 엔티티
    # 둘을 이고 있으면 CRUD 슬롯이 두 벌 충돌한다(포트 docstring 참조). 그 정책 행의
    # **생성**만 곁다리 쓰기로 store_repo.create 에 남아 있다.
    control_policy_repo = PostgresControlPolicyRepository(session_factory)
    device_queries = PostgresDeviceQueries(
        session_factory,
        offline_threshold_seconds=settings.device_offline_threshold_seconds,
        hub_offline_threshold_seconds=settings.hub_offline_threshold_seconds,
    )
    store_queries = PostgresStoreQueries(
        session_factory,
        device_offline_threshold_seconds=settings.device_offline_threshold_seconds,
        hub_offline_threshold_seconds=settings.hub_offline_threshold_seconds,
    )
    device_command_queries = PostgresDeviceCommandQueries(session_factory)
    work_order_queries = PostgresWorkOrderQueries(session_factory)
    member_queries = PostgresMemberQueries(session_factory)
    membership_queries = PostgresMembershipQueries(session_factory)
    session_queries = PostgresSessionQueries(session_factory)
    feedback_queries = PostgresFeedbackQueries(session_factory)
    control_aircon_queries = PostgresControlAirconQueries(session_factory)
    insights_queries = PostgresInsightsQueries(session_factory)
    # 절감 kWh 산식. 포트를 안 든다 — 재료는 위 조회가 낸 계약이고 그 포트는 창구가 쥔다.
    # 존 갈래와 같이 지역변수로만 산다: 이 판정을 받는 곳이 홈 창구 하나뿐이라 필드로
    # 올리면 컨테이너 밖에 소비자가 있는 것처럼 읽힌다.
    savings_estimate_service = SavingsEstimateService()
    feedback_repository = PostgresFeedbackRepository(session_factory)
    # `RegistryGateService`(대장 게이트)를 함께 받는다 — `announce` 게이트가 배치 줄을 만들기
    # 전에 "대장에 있는 물건인가"를 묻는다. `device_repo` 는 읽기 전용이다(게이트의 R
    # 슬롯 하나만 쓴다). 이 인스턴스는 사람이 노드를 허브에 배치하는 창구
    # (`NodePlacementService`, 아래에서 조립)와 공유한다 — 판정이 창구마다 갈리는 것을
    # 막으려는 게이트 자체의 존재 이유다.
    registry_gate = RegistryGateService(device_repo)
    device_assignment = DeviceAssignmentService(hub_repo, node_repo, registry_gate)
    # 대장 등록 서비스. 이름이 배치 서비스에서 넘어온 자리다(설계 결정 D5) —
    # `register`(대장) / `assign`(배치) 를 가르면서 위 줄이 전 이름을 내줬다.
    device_registration = DeviceRegistrationService(device_repo)
    report_service = ReportService(
        telemetry_repository=telemetry_repository,
        device_assignment=device_assignment,
        aircon_repository=aircon_repo,
        unit_of_work=unit_of_work,
    )
    aircon_service = AirconService(aircon_repo, device_queries, store_queries)
    # 존(매장 안의 한 공간) 갈래. 정본과 조회가 파일 단위로 갈려 있다 — 같은 어댑터가 둘 다
    # 만족하지 않는다(독립성 계약).
    zone_repo = PostgresZoneRepository(session_factory)
    zone_queries = PostgresZoneQueries(session_factory)
    # 존의 저장소·도메인 서비스는 `AppContainer` 필드가 아니다 — 지역변수로만 살고
    # 유즈케이스에 주입된 뒤 사라진다. (컨테이너가 도메인 서비스를 필드로 드는 자리도 있다 —
    # `report_service` 는 MQTT 구독자가 유즈케이스 밖에서 직접 부르고(`subscriber.on_report`),
    # 존은
    # 그 둘 중 어느 소비자도 없어 필드로 둘 이유가 없다.) 이 서비스를 받는 창구는 둘뿐이다
    # (생성·수정) — 나머지는 포트를 직접 받는다(`ZoneService` 모듈 docstring).
    zone_service = ZoneService(zone_repo, store_queries)
    # 시간표(존별 전환점)는 별도 포트다 — `ZoneRepository` 에 얹으면 `find`/`update` 슬롯이
    # 부딪힌다(그 포트 docstring). 존 저장소와 같이 지역변수로만 산다 — 창구가 유즈케이스를
    # 지나므로 컨테이너 밖에서 이 포트를 꺼내 쓰는 자리가 없다.
    zone_schedule_repo = PostgresZoneScheduleRepository(session_factory)
    # 운영 모드(자동/수동 지시)도 별도 포트다. 시간표와 갈리는 근거는 표가 다르다는 것이다 —
    # 저쪽은 벽시계 좌표에 값을 매달고, 이쪽은 절대 시각으로 지시를 쌓는다.
    # 정본과 조회가 파일 단위로 갈려 있다(독립성 계약) — 존 갈래와 같은 모양이다.
    zone_operation_mode_repo = PostgresZoneOperationModeRepository(session_factory)
    zone_mode_queries = PostgresZoneModeQueries(session_factory)
    # *"지금 어느 모드인가"* 판정. 포트를 안 든다 — 창구 둘이 각각 다른 재료를 넘긴다
    # (모드 전환은 방금 저장한 행 전부, 목록은 일부러 빈 목록). 여기에 저장소를 물리면
    # 한쪽은 방금 쓴 것을 다시 읽고, 다른 한쪽은 넘길 존 자체가 없다.
    zone_mode_service = ZoneModeService()
    # 존 대표 실온 판정. 목록 창구와 발사기(시간표 틱)가 같은 인스턴스를 나눠 쓴다 —
    # 규칙 판정이 두 벌이 되면 화면과 실제가 갈린다(그 서비스 docstring).
    zone_temperature_service = ZoneTemperatureService()
    # 시간표 변경 이력도 별도 포트다. 정본이 이력 한 줄을 쌓고, 조회가 존·회원 이름을 붙여
    # 추적 목록을 낸다 — 엮은 투영이라 정본으로는 못 낸다(그 조회 포트 docstring).
    # 소비자 셋(피드백 반영 · 확장 · 추적 창구)이 전부 유즈케이스라 지역변수로만
    # 산다 — 라우터가 이 포트를 직접 받는 창구가 하나도 없다(모드 갈래가 밟은 길 그대로다).
    zone_schedule_change_repo = PostgresZoneScheduleChangeRepository(session_factory)
    # 전환점 하나의 변경과 그 이력을 한 트랜잭션으로 묶는 도메인 서비스. 창구 셋(피드백 조정·
    # 확장·시간표 편집 — 편집은 운영자와 점주가 함께 쓴다)이 이 하나를 나눠 쓴다 — 그
    # 원자성의 소유자가 셋으로 갈리면 그중 하나가 빠뜨리는 날 시간표만 바뀌고 이력이 없는
    # 상태가 남는다.
    zone_schedule_edit_service = ZoneScheduleEditService(
        zone_schedule_repo, zone_schedule_change_repo, unit_of_work
    )
    # 읽는 쪽 판정 둘도 같은 포트를 든다 — *"지금 도는 구간"* 과 *"같은 값이던 형제 구간"* 은
    # 둘 다 그 존의 전환점 전량이 있어야 답이 나온다. 창구가 목록을 손에 쥐고 넘기던 자리를
    # 서비스가 스스로 읽게 두면, 같은 `find_all` 한 줄이 창구마다 늘어서지 않는다.
    zone_schedule_service = ZoneScheduleService(zone_schedule_repo)
    # 조정 폭·방향(*"덥다 → 1도 낮춘다"*)과 쿨다운·확장 대상 판정을 함께 진다(그 서비스
    # docstring §1·§2). 포트는 §2 가 쓴다 — §1 은 재료가 값뿐이다.
    zone_schedule_feedback_service = ZoneScheduleFeedbackService(zone_schedule_repo)
    zone_schedule_change_queries = PostgresZoneScheduleChangeQueries(session_factory)
    # 시간표에도 조회 구현이 따로 선다 — 정본(`PostgresZoneScheduleRepository`)은 존 하나의
    # 전환점을 주고받는 자리라, 존 N개의 지금 구간을 목록 화면에 실으려면 N+1 이 된다.
    zone_schedule_queries = PostgresZoneScheduleQueries(session_factory)
    # 실측 시계열도 조회 구현이 따로 선다 — 재료 표(`sensor_readings`)가 존 갈래 밖이고,
    # 정본(`PostgresTelemetryRepository`)은 원측정을 한 줄씩 내는 자리라 한 달 창을 그리면
    # 수만 행이 앱으로 나간다. 눈금으로 접는 문장이 이 어댑터다.
    reading_series_queries = PostgresReadingSeriesQueries(session_factory)
    # 규칙 구간(S4) 판정의 재료는 별도 포트를 안 든다 — `store_queries.
    # list_store_aircon_snapshots`(존 목록도 쓰는 바로 그 조회)를 발사기에도 그대로
    # 주입한다. 한때 `ZoneReadingQueries`·`PostgresZoneReadingQueries` 를 따로 세웠지만
    # SQL 이 `aircons.zone_id IS NOT NULL` 조건 하나만 빼고 이 조회와 글자까지 같았고,
    # 그 조건은 소비자(`ZoneTemperatureService`)가 이미 `zone_id is None` 을 걸러 내며
    # 지고 있어 중복이었다.
    # 실온 평균과 조건 판정도 도메인 서비스다 — 존 목록(`list_zones_usecase`)과 이 인스턴스를
    # 나눠 쓴다. 두 벌이면 화면과 실제가 갈린다(각 서비스 docstring).
    zone_schedule_rule_judgement_service = ZoneScheduleRuleJudgementService()
    # 페어링 판정의 정본. 포트를 안 든다 — 조회는 `NodeService` 가 하고 여기는 그 결과와
    # 요청 목록만 본다(그 서비스 docstring). 소비자가 둘이라 지역변수로 만들어 둘 다에
    # 넘긴다: 단건 판정은 `NodeService` 가 조회와 엮어 부르고, 배치 판정은 창구가 직접 묻는다.
    pairing_service = PairingService()
    node_service = NodeService(node_repo, aircon_repo, hub_repo, pairing_service)
    # hub_service를 먼저 만든다 — CommandService가 발행 전 허브 식별자 해석에 쓴다.
    # `node_repo`·`unit_of_work` 는 해제(unassign)가 쓴다 — 소속 해제(hubs 1행)와
    # 자식 노드 해제(nodes N행)를 한 트랜잭션으로 묶는다. 그 경계를 지는 것은 UnitOfWork 다.
    hub_service = HubService(
        hub_repository=hub_repo,
        node_repository=node_repo,
        device_queries=device_queries,
        store_queries=store_queries,
        unit_of_work=unit_of_work,
    )
    # 저장 워커(`entrypoints/store_worker/build.py`)도 같은 모양으로 만든다.
    command_ack_service = CommandAckService(device_command_repository=device_command_repo)
    # 캐시 주소가 없으면(로컬 · 개발) 앱 프로세스 안 캐시를 쓴다. 앱을 여럿 띄우면 명령 번호가
    # 겹치므로 운영 · 발표에는 캐시 주소를 반드시 둔다.
    cache = ValkeyCache.from_url(settings.cache_url) if settings.cache_url else InMemoryCache()
    # 명령 번호는 행을 넣을 때 허브별로 매긴다.
    command_number_service = CommandNumberService(
        cache=cache, device_command_log_repository=device_command_log_repo
    )
    # 앱은 명령을 직접 내보내지 않는다. 기록 → 커밋 → 작업 큐에 넣고, 보내는 일은 제어 워커의
    # 라우터가 한다. SQS 작업 큐면 수동 명령 큐에 넣고 제어 워커 프로세스가 꺼내 보낸다. 같은 프로세스
    # 큐면 그 라우터를 앱 안에서 바로 부른다 — 그때만 앱이 발행기로 명령을 내보낸다.
    job_queue: JobQueue
    in_process = settings.app_job_queue == "in_process"
    if in_process:
        # 조합 검사(`_check_job_queue_settings`)가 같은 프로세스 큐에는 발행기가 있음을 보장한다.
        assert publisher is not None
        # 발행만 한다. 부르는 곳은 아래 작업 라우터 안의 보내는 usecase(수동 · 자동 묶음)다.
        command_service = CommandService(
            publisher=publisher, hub_service=hub_service, whitelist_publisher=publisher
        )
        control_job_router = ControlJobRouter(
            send_command_usecase=SendCommandUsecase(
                device_command_repository=device_command_repo,
                hub_repository=hub_repo,
                node_repository=node_repo,
                command_service=command_service,
            ),
            # 자동 명령 묶음(`ScheduledControlJob`)을 받는다. 제어 워커의 라우터와 같은 모양이다.
            send_command_bundle_usecase=SendCommandBundleUsecase(
                device_command_repository=device_command_repo,
                hub_repository=hub_repo,
                node_repository=node_repo,
                command_service=command_service,
            ),
        )

        async def route_in_process(job: QueueJob) -> None:
            # 앱 안 작업 큐는 큐를 가르지 않는다. 스케줄 작업은 스케줄러 라우터로, 와치독 작업은 와치독
            # 라우터로, 나머지는 제어 워커 라우터로 보낸다. 두 라우터는 아래 존 시간표 · 와치독 조립에서 만든다.
            match job:
                case ScheduleJob():
                    await schedule_job_router.handle(job)
                case WatchdogJob():
                    await watchdog_job_router.handle(job)
                case _:
                    await control_job_router.handle(job)

        job_queue = InProcessJobQueue(route_in_process)
    else:
        job_queue = _build_sqs_job_queue(settings)
    command_dispatch_service = CommandDispatchService(
        device_command_repository=device_command_repo,
        job_queue=job_queue,
    )
    # 허브 화이트리스트(사람이 노드를 허브에 배치하는 창구). 위 `registry_gate` 를
    # `device_assignment`(기기가 스스로 보고할 때)와 함께 나눠 쓴다 — 대장 판정이
    # 창구마다 갈리지 않게 하려는 그 게이트 자신의 존재 이유다. 화이트리스트도 다른 수동
    # 명령처럼 행으로 기록하고 위 `command_dispatch_service` 로 넘긴다.
    hub_whitelist_service = HubWhitelistService(
        node_repo,
        hub_repo,
        command_number_service=command_number_service,
        command_dispatch_service=command_dispatch_service,
    )
    node_placement_service = NodePlacementService(node_repo, registry_gate, hub_whitelist_service)
    # 소속 판정("마지막 owner"·"연결 가능")의 정본. 포트를 안 든다 — 재료인 bool 은 어댑터의
    # SQL 이 `FOR UPDATE` 로 잠근 채 세어 넘긴다(그 서비스 docstring). 저장소 둘(회원·소속)이
    # 같은 인스턴스를 나눠 쥐고, `membership_helpers` 의 함수에는 그 인스턴스를 인자로 넘긴다.
    membership_rules_service = MembershipRulesService()
    # 엔티티 기준 분리: 회원 한 사람은 member 저장소, 회원↔매장 소속은 membership 저장소,
    # 매장 연결 키는 초대 저장소, 세션검증·컨텍스트조회·리프레시토큰은 auth 저장소가
    # 담당한다. 채널(모바일/대시보드) 기준이 아니다 — 같은 행을 채널마다 다른 어휘로
    # 읽고 쓰게 되기 때문이다.
    member_repository = PostgresMemberRepository(session_factory, membership_rules_service)
    # dev_seed_fn 주입: PostgresRefreshTokenRepository는 dev_seed 모듈을 모른다(어댑터가 다른
    # 어댑터를 직접 부르지 않는다) — dev 전용 시드 실행 함수를 여기(조립기)에서만 배선한다.
    refresh_token_repository = PostgresRefreshTokenRepository(
        session_factory, dev_seed_fn=dev_seed.ensure_dev_membership_context
    )
    auth_token_service = JwtAuthTokenService(
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    social_provider_verifier = OAuthSocialProviderVerifier(settings=settings)
    access_token_ttl = timedelta(minutes=settings.access_token_ttl_minutes)
    refresh_token_ttl = timedelta(days=settings.refresh_token_ttl_days)
    join_store_token_ttl = timedelta(minutes=settings.join_store_token_ttl_minutes)
    # 세션 게이트. 포트를 안 든다 — 컨텍스트는 부르는 쪽이 이미 조회해 넘긴다(그 서비스
    # docstring). 소비자가 둘이라 지역변수로 만들어 둘 다에 넘긴다: 발급·회전은
    # `SessionTokenService` 가 자기 안에서 태우고, 토큰 환원은 창구가 직접 묻는다.
    session_gate_service = SessionGateService()
    # TTL 정책은 여기 한 번만 배선된다 — 발급 서비스가 셋을 다 쥐고, 유스케이스는 안 받는다.
    session_token_service = SessionTokenService(
        refresh_token_repository,
        auth_token_service,
        session_gate_service,
        access_token_ttl=access_token_ttl,
        refresh_token_ttl=refresh_token_ttl,
        join_store_token_ttl=join_store_token_ttl,
    )
    # 대시보드 인증 검증기 선택: Supabase 설정이 있으면 실검증기, 없으면
    # NotConfigured 스텁을 주입 — 유스케이스는 포트만 보므로 구현 교체가 여기 국한된다.
    dashboard_token_verifier = (
        SupabaseAdminTokenVerifier(settings=settings)
        if settings.is_dashboard_supabase_auth_configured
        else NotConfiguredAdminTokenVerifier()
    )
    work_order_repo = PostgresWorkOrderRepository(session_factory)
    dashboard_admin_repository = PostgresAdminAuthRepository(session_factory)
    # 세 어댑터(회원·소속·초대) 전부 소속 조회/생성·마지막 owner 방어 로직을
    # `membership_helpers` 공유 모듈에서 가져다 쓴다(멤버십 SQL 단일 소유) — 서로를
    # 주입받을 필요가 없다(저장소 독립성 계약). 유스케이스는 엔티티별로 알맞은 어댑터를 받는다.
    membership_repository = PostgresMembershipRepository(session_factory, membership_rules_service)
    # 초대코드 해싱 시크릿은 어댑터가 쥐지 않는다 — 포트가 `code_hash` 를 받으므로
    # 원본 → 해시 변환은 발급·소비 두 usecase 몫이고, 둘이 같은 값을 받게 하는 것이 여기다.
    store_invitation_repository = PostgresStoreInvitationRepository(session_factory)
    # 부여 규칙(신규·멱등·재활성·승격)은 도메인 서비스가 진다. 부여 경로 셋(대시보드 부여·
    # owner 이전·초대 소비)이 같은 인스턴스를 나눠 쓴다 — 규칙이 한 벌이어야 하기 때문이다.
    # 경계는 안 연다(그 서비스 docstring) — 부르는 셋이 각자 UoW 를 쥔다.
    membership_grant_service = MembershipGrantService(membership_repository)

    if subscriber is not None:
        # 앱 안 MQTT 를 끄면 이 콜백들의 몫은 수신 · 저장 워커가 진다(`entrypoints/store_worker`).
        subscriber.on_report(report_service.process_report)
        subscriber.on_ack(command_ack_service.process_ack)
        # 허브 heartbeat(hub_status) → 허브 last_seen_at 갱신.
        # upsert 재사용: ON CONFLICT는 last_seen/status/updated_at만 갱신하므로
        # 기존 name·firmware를 덮지 않고, 미등록 허브는 자동 등록되어 안 터진다.
        # 시각은 조립부에서 주입한다 — 도메인 서비스는 벽시계를 직접 읽지 않는다(clock 규약 §3).
        # 이 경로는 usecase 를 거치지 않는 유일한 자동등록 진입점이라 여기가 주입 지점이다.
        subscriber.on_hub_status(lambda mac: device_assignment.upsert_hub(mac, now=utc_now()))
        # 허브 화이트리스트 보고(hub_status 에 붙는 whitelist 객체) → hubs 두 칼럼에 원문 저장.
        # 판정 없이 저장만 한다 — 서버가 phase 를 보고 자동으로 반응하지 않는다.
        # `record_whitelist_report` 는 hub_id 로 찾는데 보고는 MAC 으로 오므로, 여기서
        # MAC→Hub 조회를 한 번 거친다 — 미등록 허브의 보고는 조용히 버린다(그 허브의
        # hub_status 자체가 `on_hub_status` 로 이미 자동 등록을 거쳤을 것이므로 정상 경로에서는
        # 도달하지 않는다. 그래도 순서가 뒤집히는 경합에 대비해 존재를 다시 확인한다).

        subscriber.on_hub_whitelist_report(
            lambda hub_mac, report, now: _record_hub_whitelist_report(
                hub_repo, command_ack_service, hub_mac=hub_mac, report=report, observed_at=now
            )
        )

    # 존 시간표 계산 — 앱 안 틱이 경계마다 계산 시작 신호를 앱 안 작업 큐에 넣으면, 스케줄러
    # 라우터가 버킷으로 펼치고 버킷마다 계산한다. 기록한 명령은 같은 큐를 거쳐 제어 워커의 라우터로
    # 간다. 둘 다 한 주기보다 오래된 신호 · 버킷을 버리려고 주기를 받는다. 여기가
    # `ZoneOperationModeRepository.find_effective_for_zones` 의 프로덕션 호출자다.
    tick_period = timedelta(seconds=settings.zone_schedule_tick_seconds)
    # 앱 안에서 스케줄 · 와치독 작업을 처리하는 라우터는 같은 프로세스 큐에서만 둔다. SQS 작업 큐면
    # 앱 틱의 신호 · 점검은 큐로 나가고, 스케줄러 · 와치독 워커가 같은 라우터로 처리한다.
    schedule_job_router: ScheduleJobRouter | None = None
    if in_process:
        schedule_job_router = ScheduleJobRouter(
            fan_out_buckets_usecase=FanOutBucketsUsecase(job_queue, max_age=tick_period),
            dispatch_zone_schedule_usecase=DispatchZoneScheduleUsecase(
                store_repository=store_repo,
                zone_queries=zone_queries,
                zone_operation_mode_repository=zone_operation_mode_repo,
                zone_mode_service=zone_mode_service,
                zone_schedule_service=zone_schedule_service,
                device_command_queries=device_command_queries,
                device_command_repository=device_command_repo,
                store_queries=store_queries,
                zone_temperature_service=zone_temperature_service,
                zone_schedule_rule_judgement_service=zone_schedule_rule_judgement_service,
                store_business_hours_service=StoreBusinessHoursService(),
                command_number_service=command_number_service,
                job_queue=job_queue,
                period=tick_period,
            ),
        )
    zone_schedule_tick = ZoneScheduleTick(
        job_queue, settings.zone_schedule_tick_seconds, buckets=settings.tick_buckets
    )
    # 와치독 — 앱 안 와치독 틱이 1분 경계마다 점검을 앱 안 작업 큐에 넣으면, 와치독 라우터가 안 나간
    # 명령을 골라 같은 큐에 다시 넣고, 그 작업은 제어 워커의 라우터로 간다. 와치독 워커
    # (`entrypoints/watchdog/build.py`)도 같은 값으로 만든다.
    watchdog_period = timedelta(seconds=settings.watchdog_interval_seconds)
    watchdog_job_router: WatchdogJobRouter | None = None
    if in_process:
        watchdog_job_router = WatchdogJobRouter(
            requeue_unsent_commands_usecase=RequeueUnsentCommandsUsecase(
                device_command_repo,
                job_queue=job_queue,
                requeue_after=timedelta(seconds=settings.requeue_after_seconds),
                command_ttl=timedelta(seconds=settings.command_ttl_seconds),
                max_age=2 * watchdog_period,
            )
        )
    watchdog_tick = WatchdogTick(job_queue, settings.watchdog_interval_seconds)

    list_dashboard_stores_usecase = ListStoresUsecase(store_queries)

    # 재발급 규칙은 도메인 서비스가 진다. 발급 경로 둘(단독·매장 생성에 딸림)이 같은
    # 인스턴스를 나눠 쓴다 — 규칙이 한 벌이어야 하기 때문이다.
    invitation_issue_service = StoreInvitationIssueService(store_invitation_repository)

    return AppContainer(
        settings=settings,
        engine=engine,
        schema_readiness=schema_readiness,
        unit_of_work=unit_of_work,
        publisher=publisher,
        subscriber=subscriber,
        zone_schedule_tick=zone_schedule_tick,
        schedule_job_router=schedule_job_router,
        watchdog_tick=watchdog_tick,
        watchdog_job_router=watchdog_job_router,
        report_service=report_service,
        social_login_usecase=SocialLoginUsecase(
            member_repository,
            session_queries,
            social_provider_verifier,
            session_token_service,
        ),
        dev_auth_token_usecase=DevAuthTokenUsecase(
            refresh_token_repository,
            session_queries,
            session_token_service,
            enabled=settings.enable_dev_auth_token,
        ),
        # 연결 키 소비(소진 + 소속 부여)와 세션 발급이 한 유스케이스다. UoW 경계는 여기가 쥔다.
        join_store_usecase=JoinStoreUsecase(
            store_invitation_repository,
            store_repo,
            member_repository,
            membership_grant_service,
            unit_of_work,
            auth_token_service,
            session_token_service,
            invite_code_hash_secret=settings.invite_code_hash_secret,
        ),
        refresh_token_usecase=RefreshTokenUsecase(
            refresh_token_repository,
            session_queries,
            auth_token_service,
            session_token_service,
        ),
        logout_usecase=LogoutUsecase(refresh_token_repository, auth_token_service),
        resolve_mobile_session_usecase=ResolveMobileSessionUsecase(
            session_queries,
            auth_token_service,
            session_gate_service,
        ),
        get_mobile_home_usecase=GetMobileHomeUsecase(
            store_queries,
            insights_queries,
            savings_estimate_service,
        ),
        # 존 저장소를 함께 받는다 — 앱이 실어 보낸 `zone_id` 가 이 매장 것인지 묻는 R
        # 슬롯 하나만 쓴다(귀속을 저장하기 전의 경계 확인). 판정과 이력 저장소·UoW 는
        # *"더워요·추워요"* 가 지금 구간의 설정 온도를 1도 조정하는 경로가 쓴다 —
        # `comfort_feedback` 한 줄과 시간표·이력이 한 트랜잭션이라야 설명할 수 없는 변경이
        # 안 생긴다. 시간표와 이력을 묶는 것은 `zone_schedule_edit_service` 가 진다.
        # 시간표 저장소는 **직접 안 받는다** — 지금 구간을 찾는 것은 `zone_schedule_service`,
        # 조정 폭과 쿨다운은 `zone_schedule_feedback_service` 가 지고 그 둘이 포트를 대신 든다.
        create_feedback_usecase=CreateFeedbackUsecase(
            feedback_repository,
            zone_repo,
            zone_schedule_change_repo,
            zone_schedule_service,
            zone_schedule_feedback_service,
            zone_schedule_edit_service,
            unit_of_work,
        ),
        get_recent_events_usecase=GetRecentEventsUsecase(feedback_queries),
        get_mobile_settings_usecase=GetStoreSettingsUsecase(store_queries),
        update_mobile_business_hours_usecase=UpdateStoreBusinessHoursUsecase(store_repo),
        update_mobile_temperature_range_usecase=UpdateStoreTemperatureRangeUsecase(control_policy_repo),
        list_dashboard_stores_usecase=list_dashboard_stores_usecase,
        get_dashboard_store_detail_usecase=GetStoreDetailUsecase(store_queries),
        get_dashboard_sensor_reading_logs_usecase=GetSensorReadingLogsUsecase(telemetry_repository),
        get_dashboard_commands_logs_usecase=GetCommandsLogsUsecase(device_command_log_repo),
        manual_control_usecase=ManualControlUsecase(
            device_command_queries, command_number_service, command_dispatch_service
        ),
        resolve_dashboard_session_usecase=ResolveDashboardSessionUsecase(
            dashboard_token_verifier,
            dashboard_admin_repository,
            dev_mode=settings.enable_dev_dashboard_auth,
            allow_dev_mode=settings.allows_dev_dashboard_auth,
        ),
        list_dashboard_users_usecase=ListMembersUsecase(member_queries),
        get_dashboard_user_usecase=GetMemberUsecase(member_repository, membership_queries),
        update_dashboard_user_usecase=UpdateMemberUsecase(member_repository, membership_queries),
        suspend_dashboard_user_usecase=SuspendMemberUsecase(member_repository, membership_queries),
        list_dashboard_memberships_usecase=ListMembershipsUsecase(member_repository, membership_queries),
        # 부여·owner 이전 둘만 UoW 를 받는다 — 부여 규칙이 `find_by` 뒤에 `create`/`update`
        # 를 붙이는 자리라 그 둘이 한 트랜잭션이어야 한다. 수정·보관은 U 슬롯 한 번이라
        # 저장소 자신의 `write_tx` 가 이미 경계다(중첩은 UoW 가 거절한다).
        create_dashboard_membership_usecase=CreateMembershipUsecase(
            membership_grant_service, membership_queries
        ),
        update_dashboard_membership_usecase=UpdateMembershipUsecase(
            membership_repository, membership_queries
        ),
        archive_dashboard_membership_usecase=ArchiveMembershipUsecase(
            membership_repository, membership_queries
        ),
        transfer_store_owner_usecase=TransferStoreOwnerUsecase(membership_grant_service, membership_queries),
        register_device_usecase=RegisterDeviceUsecase(device_registration),
        list_devices_usecase=ListDevicesUsecase(device_queries),
        # 수정만 `node_repo`·`unit_of_work` 를 함께 받는다 — 용도 전환이 `devices` 와
        # `nodes` 를 한 트랜잭션에서 바꾸고, 그 경계에서 복합 FK 검사를 커밋 시점으로
        # 미뤄야 하기 때문이다(설계 제약 C6). 나머지 셋은 대장 한 줄만 만진다.
        # `device_registration` 은 등록 창구와 같은 것을 받는다 — `serial_no` 충돌 판정이
        # 그 서비스 한 자리에 있어 두 창구가 같은 답을 낸다.
        update_device_usecase=UpdateDeviceUsecase(
            device_repo, node_repo, device_queries, unit_of_work, device_registration
        ),
        delete_device_usecase=DeleteDeviceUsecase(device_repo, device_queries),
        retire_device_usecase=RetireDeviceUsecase(device_repo, device_queries),
        # 되살림은 조회 포트를 안 받는다 — 막을 것이 없어 배치를 물을 이유가 없다.
        restore_device_usecase=RestoreDeviceUsecase(device_repo),
        create_aircon_usecase=CreateAirconUsecase(aircon_service),
        update_aircon_usecase=UpdateAirconUsecase(aircon_service),
        create_store_invitation_usecase=CreateStoreInvitationUsecase(
            invitation_issue_service,
            store_repo,
            unit_of_work,
            # 시크릿 소유자는 설정이고, 발급(usecase)과 소비(usecase)가 **같은 값**을 받아야
            # 한다 — 갈리면 발급한 키로 합류가 안 된다(무증상). 배선이 한 곳인 이유다.
            invite_code_hash_secret=settings.invite_code_hash_secret,
        ),
        revoke_store_invitation_usecase=RevokeStoreInvitationUsecase(
            store_invitation_repository, store_queries
        ),
        list_aircons_with_nodes_usecase=ListAirconsWithNodesUsecase(aircon_service),
        get_aircon_detail_usecase=GetAirconDetailUsecase(aircon_service),
        delete_aircon_usecase=DeleteAirconUsecase(aircon_service),
        pair_nodes_with_aircon_usecase=PairNodesWithAirconUsecase(node_service, pairing_service),
        unpair_node_from_aircon_usecase=UnpairNodeFromAirconUsecase(node_service),
        # 존 창구 일곱 — **받는 것이 창구마다 다르다.** 도메인 서비스는 판정이 있는 둘만
        # 받는다(생성·수정. 둘 다 이름 충돌을 `is_name_taken` 으로 묻고, 생성은 매장 실재
        # 확인까지 그 서비스에 있다) — 나머지 다섯은 얹을 판정이 없어 포트를 직접 받는다
        # (`ZoneService` 모듈 docstring). 쓰기 둘만 시계를 받고(기본값 `utc_now`), 읽기 둘과
        # 삭제·배정·해제는 시각을 안 쓴다 — 배정은 `aircons.updated_at` 을 일부러 안
        # 움직인다(`Aircon.enter_zone`).
        #
        # 배정·해제가 `aircon_repo` 를 받는 것이 이 배선의 요점이다: `aircons` 의 배정을 쓰는
        # 것은 그 테이블 정본의 일이라 존 저장소에는 배정 슬롯이 없다(존 저장소가 그 컬럼을
        # 만지는 자리는 `delete` 의 참조 해제 하나뿐이다).
        create_zone_usecase=CreateZoneUsecase(zone_service, zone_schedule_repo, unit_of_work),
        get_zone_detail_usecase=GetZoneDetailUsecase(zone_queries),
        update_zone_usecase=UpdateZoneUsecase(zone_service, zone_repo, zone_queries),
        delete_zone_usecase=DeleteZoneUsecase(zone_repo),
        assign_aircon_to_zone_usecase=AssignAirconToZoneUsecase(zone_repo, aircon_repo),
        detach_aircon_from_zone_usecase=DetachAirconFromZoneUsecase(aircon_repo),
        # 시간표 둘은 **존 저장소를 함께 받는다** — 빈 시간표와 존 부재가 저장소에서 같은
        # 빈 목록이라, 존 실재를 먼저 묻는 것이 그 둘을 가르는 유일한 자리다(C3).
        # 저장은 **이력 저장소와 경계도 받는다** — 운영자가 고친 것도 남아야 사장님 눈에
        # 우리가 고친 것과 자기가 누른 것이 갈리고(`ScheduleChangeCause.OPERATOR`),
        # 확장이 그 저장을 봐야 옛 묶음에 새 행을 얹지 않는다. 시간표와 이력이 갈리면
        # 그 "안 남은" 상태가 그대로 재발 조건이라 `unit_of_work` 로 묶는다(형제 셋과 같다).
        # 조회는 둘 다 안 받는다 — 읽기뿐이다.
        get_zone_schedule_usecase=GetZoneScheduleUsecase(zone_repo, zone_schedule_repo),
        # 통계 탭 그래프도 **존 저장소를 함께 받는다** — 빈 창과 존 부재가 조회에서 같은
        # 빈 배열이라, 존 실재를 먼저 묻는 것이 그 둘을 가르는 유일한 자리다(위 시간표와
        # 같은 자리·같은 근거).
        get_zone_readings_usecase=GetZoneReadingsUsecase(zone_repo, reading_series_queries),
        # 계단 오버레이는 **시간표 저장소 대신 도메인 서비스를 받는다** — 창 시작을
        # 지배하던 값과 자정 계단은 둘 다 전환점 전량을 봐야 나오는 판정이라, 창구가
        # 목록을 손에 쥐면 그 판정이 여기로 새어 나온다(그 서비스 모듈 docstring).
        get_zone_setpoint_history_usecase=GetZoneSetpointHistoryUsecase(zone_repo, zone_schedule_service),
        save_zone_schedule_usecase=SaveZoneScheduleUsecase(
            zone_repo,
            zone_schedule_repo,
            zone_schedule_edit_service,
            unit_of_work,
        ),
        # 확장은 **존 저장소를 안 받는다** — 존 실재 확인이 필요 없어서다: 피드백 행이
        # (그 행의 존 귀속이 곧 대상) 대상 존을 정하고, 존이 사라졌으면 쓰기 슬롯이 부재를
        # 값으로 답해 그 자리에서 접힌다. 시간표 저장소도 안 받는다 — 번질 대상을 고르는
        # `zone_schedule_feedback_service` 가 그 포트를 든다.
        expand_feedback_usecase=ExpandFeedbackUsecase(
            feedback_repository,
            zone_schedule_change_repo,
            zone_schedule_feedback_service,
            zone_schedule_edit_service,
            unit_of_work,
        ),
        # 추적 창구는 조회 포트 하나만 받는다 — 읽기뿐이라 쓰기 경계가 없다.
        list_zone_schedule_changes_usecase=ListZoneScheduleChangesUsecase(zone_schedule_change_queries),
        # 목록은 조회 포트 **넷**을 받는다 — 존과 모드가 다른 조인이라 포트가 갈려 있고
        # (`ZoneModeQueries` docstring), 배지를 그리려면 한 창구가 둘을 함께 읽어야 한다.
        # 셋째는 매장 축 조회다 — 존 대표 온도의 재료인 에어컨별 최신 리딩이 거기서 온다.
        # 넷째가 시간표 조회다 — *"지금 몇 도로 돌고 언제 바뀌나"* 를 존마다 물으면 그 수가
        # 화면이 그리는 존 수만큼 늘어난다(`ZoneScheduleQueries` docstring).
        # 판정까지 다섯인 것은 모드 조회에 없는 존의 배지를 도메인에 물어 받기 때문이다.
        list_zones_usecase=ListZonesUsecase(
            zone_queries,
            zone_mode_queries,
            store_queries,
            zone_schedule_queries,
            zone_mode_service,
            zone_temperature_service,
            zone_schedule_rule_judgement_service,
        ),
        # 모드 전환도 **존 저장소를 함께 받는다** — 모드 저장 포트에 매장 인자가 없어
        # (그 포트 docstring) 남의 매장 존인지 묻는 자리가 창구뿐이다.
        set_zone_operation_mode_usecase=SetZoneOperationModeUsecase(
            zone_repo, zone_operation_mode_repo, zone_mode_service
        ),
        list_hubs_usecase=ListHubsUsecase(hub_service),
        assign_hub_usecase=AssignHubUsecase(hub_service),
        get_hub_detail_usecase=GetHubDetailUsecase(hub_service),
        unassign_hub_usecase=UnassignHubUsecase(hub_service),
        list_unassigned_nodes_usecase=ListUnassignedNodesUsecase(node_service),
        list_unassigned_hubs_usecase=ListUnassignedHubsUsecase(hub_service),
        place_node_on_hub_usecase=PlaceNodeOnHubUsecase(
            hub_repo, hub_whitelist_service, node_placement_service
        ),
        unplace_node_from_hub_usecase=UnplaceNodeFromHubUsecase(
            hub_repo, node_placement_service, hub_whitelist_service
        ),
        sync_hub_whitelist_usecase=SyncHubWhitelistUsecase(hub_repo, hub_whitelist_service),
        get_hub_whitelist_usecase=GetHubWhitelistUsecase(hub_repo, node_repo, hub_whitelist_service),
        send_device_setting_usecase=SendDeviceSettingUsecase(
            hub_service=hub_service,
            node_service=node_service,
            command_number_service=command_number_service,
            command_dispatch_service=command_dispatch_service,
        ),
        get_hub_command_logs_usecase=GetHubCommandLogsUsecase(hub_service, device_command_log_repo),
        api_key=settings.api_key or None,
        get_store_schedule_usecase=GetStoreScheduleUsecase(store_queries),
        save_store_schedule_usecase=SaveStoreScheduleUsecase(store_repo),
        get_control_status_usecase=GetControlStatusUsecase(
            aircon_queries=control_aircon_queries,
        ),
        # 매장 생성과 소유자 초대 발급이 한 트랜잭션이라 초대 저장소·UoW·시크릿을 함께
        # 받는다. 시크릿은 단독 발급·소비 경로와 **같은 값**이어야 한다.
        create_store_usecase=CreateStoreUsecase(
            store_repo,
            invitation_issue_service,
            unit_of_work,
            invite_code_hash_secret=settings.invite_code_hash_secret,
        ),
        create_work_order_usecase=CreateWorkOrderUsecase(work_order_repo, hub_repo, node_repo, store_queries),
        list_work_orders_usecase=ListWorkOrdersUsecase(work_order_queries),
        get_work_order_detail_usecase=GetWorkOrderDetailUsecase(work_order_queries),
        check_database_readiness_usecase=CheckDatabaseReadinessUsecase(schema_readiness),
        # 완료는 매장을 승격시키므로 `store_repo` 와 `unit_of_work` 를 함께 받는다.
        # 취소는 **일부러 안 받는다** — 취소가 매장을 올리는 회귀를 배선에서 막는다.
        complete_work_order_usecase=CompleteWorkOrderUsecase(
            work_order_repo, store_repo, work_order_queries, unit_of_work
        ),
        cancel_work_order_usecase=CancelWorkOrderUsecase(work_order_repo, work_order_queries, unit_of_work),
    )
