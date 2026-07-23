"""애플리케이션 Composition Root — 의존성 주입 배선.

목적: 프로세스 기동 시 인프라 어댑터·도메인 서비스·유스케이스를 한 번 조립해
    AppContainer(불변 dataclass)로 넘겨준다. 라우터/구독자는 이 컨테이너에서
    이미 배선된 유스케이스만 꺼내 쓴다.

핵심 책임:
    - 구체 어댑터 생성(PostgresRepository, MqttPublisher/Subscriber, JWT/OAuth 등)
    - 도메인 서비스 조립 후 유스케이스 생성자에 포트/서비스 주입
    - MQTT 인바운드 콜백을 도메인 서비스 핸들러에 연결(subscriber.on_*)

조립 규약:
    - "구체는 여기서만 안다" — 구체 어댑터 타입 지식은 이 파일에 격리하고, 유스케이스·도메인은
      포트 타입만 받는다(예: control_override_repository는 ControlOverrideRepository 포트로
      선언 후 PostgresControlOverrideRepository 주입). 그래서 이 파일만이 모든 레이어를
      import 해도 되는 예외 지점이다.
    - DB 엔진은 프로세스당 하나 — repo(PostgresRepository)가 소유한 엔진을 재사용하고,
      여기서 엔진을 새로 만들지 않는다(sessionmaker도 하나만 만들어 공유).

주요 협력자: app.core.adapters(구체 구현), app.core.application(유스케이스),
    app.core.domain.services(도메인 서비스), app.core.ports(계약 타입), Settings.
"""

import logging
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy.orm import sessionmaker

from app.common.config import Settings
from app.core.adapters.inbound.mqtt_subscriber import MqttSubscriber
from app.core.adapters.outbound.auth.jwt_auth_token_service import JwtAuthTokenService
from app.core.adapters.outbound.messaging.mqtt_publisher import MqttPublisher
from app.core.adapters.outbound.auth.oauth_social_provider_verifier import OAuthSocialProviderVerifier
from app.core.adapters.outbound.persistence.postgres_device_repository import PostgresDeviceRepository
from app.core.adapters.outbound.persistence.postgres_admin_membership_repository import (
    PostgresAdminMembershipRepository,
)
from app.core.adapters.outbound.persistence.postgres_admin_user_repository import (
    PostgresAdminUserRepository,
)
from app.core.adapters.outbound.persistence.postgres_work_order_repository import PostgresWorkOrderRepository
from app.core.adapters.outbound.persistence.postgres_auth_repository import PostgresAuthRepository
from app.core.adapters.outbound.persistence.postgres_member_repository import PostgresMemberRepository
from app.core.adapters.outbound.persistence.postgres_admin_auth_repository import (
    PostgresAdminAuthRepository,
)
from app.core.adapters.outbound.persistence.postgres_control_zone_repository import (
    PostgresControlZoneRepository,
)
from app.core.adapters.outbound.persistence.postgres_feedback_repository import PostgresFeedbackRepository
from app.core.adapters.outbound.persistence.postgres_insights_repository import PostgresInsightsRepository
from app.core.adapters.outbound.persistence.postgres_repo import PostgresRepository
from app.core.adapters.outbound.persistence.postgres_store_repository import PostgresStoreRepository
from app.core.adapters.outbound.auth.not_configured_dashboard_token_verifier import (
    NotConfiguredAdminTokenVerifier,
)
from app.core.adapters.outbound.auth.supabase_dashboard_token_verifier import SupabaseAdminTokenVerifier
from app.core.application import (
    ArchiveMembershipUsecase,
    CreateMembershipUsecase,
    CreateUserUsecase,
    CreateMobileFeedbackUsecase,
    CancelWorkOrderUsecase,
    CompleteWorkOrderUsecase,
    CreateWorkOrderUsecase,
    DevAuthTokenUsecase,
    CreateAirconUsecase,
    CreateStoreInvitationUsecase,
    DeleteAirconUsecase,
    GetAirconDetailUsecase,
    GetCommandsLogsUsecase,
    GetControlStatusUsecase,
    GetCurrentSessionUsecase,
    GetUserUsecase,
    GetHubDetailUsecase,
    GetSavingsEstimateUsecase,
    GetSensorReadingLogsUsecase,
    GetMobileRecentEventsUsecase,
    HubStatusUsecase,
    JoinStoreUsecase,
    ListAirconsWithNodesUsecase,
    ListMembershipsUsecase,
    ListUsersUsecase,
    ListHubsUsecase,
    ListUnassignedNodesUsecase,
    ListUnregisteredHubsUsecase,
    ListWorkOrdersUsecase,
    GetWorkOrderDetailUsecase,
    LogoutUsecase,
    ManageOverrideUsecase,
    ManualControlUsecase,
    PairNodesWithAirconUsecase,
    RefreshTokenUsecase,
    RegisterHubUsecase,
    RevokeStoreInvitationUsecase,
    SocialLoginUsecase,
    SuspendUserUsecase,
    TestUsecase,
    TransferStoreOwnerUsecase,
    UnpairNodeFromAirconUsecase,
    UnregisterHubUsecase,
    UpdateAirconUsecase,
    UpdateMembershipUsecase,
    UpdateUserUsecase,
    VerifyDashboardAdminUsecase,
)
from app.core.application.store import (
    CreateStoreUsecase,
    GetStoreStatusSnapshotUsecase,
    GetStoreSettingsUsecase,
    GetStoreDetailUsecase,
    GetStoreScheduleUsecase,
    ListStoresUsecase,
    SaveStoreScheduleUsecase,
    UpdateStoreBusinessHoursUsecase,
    UpdateStoreTemperatureRangeUsecase,
)
from app.core.application.device import (
    ResetHubUsecase,
    ResetNodeUsecase,
    SetIntervalUsecase,
    SetProtocolUsecase,
)
from app.core.adapters.outbound.persistence.postgres_control_override_repository import (
    PostgresControlOverrideRepository,
)
from app.core.ports.repositories.control_override_repository import ControlOverrideRepository
from app.core.domain.services import (
    AirconService,
    CommandService,
    DeviceRegistrationService,
    HubService,
    NodeConfigService,
    NodeService,
    ReportService,
    SavingsEstimateService,
)


_container_logger = logging.getLogger(__name__)


@dataclass
class AppContainer:
    # 조립 완료물의 정적 목록. 여기 선언 타입은 되도록 포트/서비스 추상을 향하고
    # (예: control_override_repository는 포트 타입), 구체 주입은 build 함수가 담당한다.
    settings: Settings
    repo: PostgresRepository
    publisher: MqttPublisher
    subscriber: MqttSubscriber
    report_service: ReportService
    command_service: CommandService
    hub_status_usecase: HubStatusUsecase
    social_login_usecase: SocialLoginUsecase
    dev_auth_token_usecase: DevAuthTokenUsecase
    join_store_usecase: JoinStoreUsecase
    refresh_token_usecase: RefreshTokenUsecase
    logout_usecase: LogoutUsecase
    get_current_session_usecase: GetCurrentSessionUsecase
    get_mobile_home_usecase: GetStoreStatusSnapshotUsecase
    create_mobile_feedback_usecase: CreateMobileFeedbackUsecase
    get_mobile_recent_events_usecase: GetMobileRecentEventsUsecase
    get_mobile_settings_usecase: GetStoreSettingsUsecase
    update_mobile_business_hours_usecase: UpdateStoreBusinessHoursUsecase
    update_mobile_temperature_range_usecase: UpdateStoreTemperatureRangeUsecase
    list_dashboard_stores_usecase: ListStoresUsecase
    get_dashboard_store_detail_usecase: GetStoreDetailUsecase
    get_dashboard_sensor_reading_logs_usecase: GetSensorReadingLogsUsecase
    get_dashboard_commands_logs_usecase: GetCommandsLogsUsecase
    dashboard_manual_control_usecase: ManualControlUsecase
    get_dashboard_savings_estimate_usecase: GetSavingsEstimateUsecase
    verify_admin_usecase: VerifyDashboardAdminUsecase
    list_dashboard_users_usecase: ListUsersUsecase
    get_dashboard_user_usecase: GetUserUsecase
    create_dashboard_user_usecase: CreateUserUsecase
    update_dashboard_user_usecase: UpdateUserUsecase
    suspend_dashboard_user_usecase: SuspendUserUsecase
    list_dashboard_memberships_usecase: ListMembershipsUsecase
    create_dashboard_membership_usecase: CreateMembershipUsecase
    update_dashboard_membership_usecase: UpdateMembershipUsecase
    archive_dashboard_membership_usecase: ArchiveMembershipUsecase
    transfer_store_owner_usecase: TransferStoreOwnerUsecase
    create_aircon_usecase: CreateAirconUsecase
    create_store_invitation_usecase: CreateStoreInvitationUsecase
    revoke_store_invitation_usecase: RevokeStoreInvitationUsecase
    list_aircons_with_nodes_usecase: ListAirconsWithNodesUsecase
    get_aircon_detail_usecase: GetAirconDetailUsecase
    delete_aircon_usecase: DeleteAirconUsecase
    pair_nodes_with_aircon_usecase: PairNodesWithAirconUsecase
    unpair_node_from_aircon_usecase: UnpairNodeFromAirconUsecase
    update_aircon_usecase: UpdateAirconUsecase
    list_hubs_usecase: ListHubsUsecase
    register_hub_usecase: RegisterHubUsecase
    get_hub_detail_usecase: GetHubDetailUsecase
    unregister_hub_usecase: UnregisterHubUsecase
    list_unassigned_nodes_usecase: ListUnassignedNodesUsecase
    list_unregistered_hubs_usecase: ListUnregisteredHubsUsecase
    create_work_order_usecase: CreateWorkOrderUsecase
    list_work_orders_usecase: ListWorkOrdersUsecase
    get_work_order_detail_usecase: GetWorkOrderDetailUsecase
    complete_work_order_usecase: CompleteWorkOrderUsecase
    cancel_work_order_usecase: CancelWorkOrderUsecase
    set_protocol_usecase: SetProtocolUsecase
    set_interval_usecase: SetIntervalUsecase
    reset_node_usecase: ResetNodeUsecase
    reset_hub_usecase: ResetHubUsecase
    test_usecase: TestUsecase
    api_key: str | None
    control_override_repository: ControlOverrideRepository
    get_store_schedule_usecase: GetStoreScheduleUsecase
    save_store_schedule_usecase: SaveStoreScheduleUsecase
    get_control_status_usecase: GetControlStatusUsecase
    manage_override_usecase: ManageOverrideUsecase
    create_store_usecase: CreateStoreUsecase


def build_app_container(settings: Settings) -> AppContainer:
    repo = PostgresRepository(
        settings.database_url,
        command_ack_ttl_seconds=settings.dashboard_command_ack_ttl_seconds,
    )
    try:
        # DB 연결/스키마를 배선 초기에 강제 검증 — 기동 시 실패를 크래시로 드러내
        # 반쪽짜리 컨테이너로 요청을 받다 뒤늦게 터지는 상황을 막는다(fail-fast).
        repo.verify_ready()
    except Exception:
        _container_logger.exception(
            "app container build failed",
            extra={
                "_obs": {
                    "event": "app_container_build_failed",
                    "log_group": "system",
                    "payload": {"component": "repo.verify_ready"},
                }
            },
        )
        raise
    publisher = MqttPublisher(settings.mqtt_broker_host, settings.mqtt_broker_port)
    subscriber = MqttSubscriber(settings.mqtt_broker_host, settings.mqtt_broker_port)
    # ORM(Session) 기반 저장소는 sessionmaker 를 주입받는다. 별도 엔진을 또 만들지
    # 않고 repo(PostgresRepository)가 소유한 프로세스 단일 엔진을 재사용해
    # sessionmaker 하나를 만든다 — auth 저장소와 device 저장소가 이 팩토리를 공유한다.
    # (아직 raw text() SQL을 쓰는 리포도 이 세션 위에서 실행 — ORM 표현식 전환은 순차.)
    session_factory = sessionmaker(repo.engine)
    device_repo = PostgresDeviceRepository(
        session_factory,
        offline_threshold_seconds=settings.device_offline_threshold_seconds,
        hub_offline_threshold_seconds=settings.hub_offline_threshold_seconds,
    )
    store_repo = PostgresStoreRepository(
        session_factory,
        device_offline_threshold_seconds=settings.device_offline_threshold_seconds,
        hub_offline_threshold_seconds=settings.hub_offline_threshold_seconds,
    )
    control_zone_repository = PostgresControlZoneRepository(session_factory)
    insights_repository = PostgresInsightsRepository(session_factory)
    feedback_repository = PostgresFeedbackRepository(session_factory)
    device_registration = DeviceRegistrationService(device_repo)
    report_service = ReportService(repo=repo, device_registration=device_registration)
    aircon_service = AirconService(device_repo, store_repo)
    node_service = NodeService(device_repo)
    # hub_service를 먼저 만든다 — CommandService가 발행 전 허브 식별자 해석에 쓴다.
    hub_service = HubService(device_repo, store_repo)
    command_service = CommandService(repo=repo, publisher=publisher, hub_service=hub_service)
    node_config_service = NodeConfigService()
    # 무상태 도메인 서비스 — 인스턴스 하나를 홈 화면·대시보드 절감 유스케이스가 공유한다.
    savings_estimate_service = SavingsEstimateService()
    # 바운디드 컨텍스트 분리: 회원/초대/멤버십생성은 member 저장소(초대코드 해싱 시크릿 소유),
    # 세션검증·컨텍스트조회·리프레시토큰은 auth 저장소가 담당한다.
    member_repository = PostgresMemberRepository(
        session_factory,
        invite_code_hash_secret=settings.invite_code_hash_secret,
    )
    auth_repository = PostgresAuthRepository(session_factory)
    auth_token_service = JwtAuthTokenService(
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    social_provider_verifier = OAuthSocialProviderVerifier(settings=settings)
    access_token_ttl = timedelta(minutes=settings.access_token_ttl_minutes)
    refresh_token_ttl = timedelta(days=settings.refresh_token_ttl_days)
    join_store_token_ttl = timedelta(minutes=settings.join_store_token_ttl_minutes)
    # 대시보드 인증 검증기 선택: Supabase 설정이 있으면 실검증기, 없으면
    # NotConfigured 스텁을 주입 — 유스케이스는 포트만 보므로 구현 교체가 여기 국한된다.
    dashboard_token_verifier = (
        SupabaseAdminTokenVerifier(settings=settings)
        if settings.is_dashboard_supabase_auth_configured
        else NotConfiguredAdminTokenVerifier()
    )
    work_order_repo = PostgresWorkOrderRepository(session_factory)
    dashboard_admin_repository = PostgresAdminAuthRepository(repo.engine)
    # 회원 CRUD 어댑터는 멤버십 어댑터를 주입받아 소속 조립·초기 멤버십·마지막 owner 방어 헬퍼를
    # 재사용한다(멤버십 SQL 단일 소유). 유스케이스는 관심사별로 알맞은 어댑터를 받는다.
    admin_membership_repository = PostgresAdminMembershipRepository(repo.engine)
    admin_user_repository = PostgresAdminUserRepository(repo.engine, admin_membership_repository)

    subscriber.on_report(report_service.process_report)
    subscriber.on_ack(command_service.process_ack)
    # 허브 heartbeat(hub_status) → 허브 last_seen_at 갱신.
    # upsert 재사용: ON CONFLICT는 last_seen/status/updated_at만 갱신하므로
    # 기존 name·firmware를 덮지 않고, 미등록 허브는 자동 등록되어 안 터진다.
    subscriber.on_hub_status(device_registration.upsert_hub)

    # 포트 타입으로 선언하고 구체 어댑터를 주입 — 이 명시적 어노테이션이
    # "안쪽은 포트만 안다"는 규칙을 조립 지점에서 문서화한다.
    control_override_repository: ControlOverrideRepository = PostgresControlOverrideRepository(repo.engine)

    list_dashboard_stores_usecase = ListStoresUsecase(store_repo)

    return AppContainer(
        settings=settings,
        repo=repo,
        publisher=publisher,
        subscriber=subscriber,
        report_service=report_service,
        command_service=command_service,
        hub_status_usecase=HubStatusUsecase(command_service),
        social_login_usecase=SocialLoginUsecase(
            member_repository,
            auth_repository,
            social_provider_verifier,
            auth_token_service,
            access_token_ttl=access_token_ttl,
            refresh_token_ttl=refresh_token_ttl,
            join_store_token_ttl=join_store_token_ttl,
        ),
        dev_auth_token_usecase=DevAuthTokenUsecase(
            auth_repository,
            auth_token_service,
            enabled=settings.enable_dev_auth_token,
            access_token_ttl=access_token_ttl,
            refresh_token_ttl=refresh_token_ttl,
        ),
        join_store_usecase=JoinStoreUsecase(
            member_repository,
            auth_repository,
            auth_token_service,
            access_token_ttl=access_token_ttl,
            refresh_token_ttl=refresh_token_ttl,
        ),
        refresh_token_usecase=RefreshTokenUsecase(
            auth_repository,
            auth_token_service,
            access_token_ttl=access_token_ttl,
            refresh_token_ttl=refresh_token_ttl,
        ),
        logout_usecase=LogoutUsecase(auth_repository, auth_token_service),
        get_current_session_usecase=GetCurrentSessionUsecase(auth_repository, auth_token_service),
        get_mobile_home_usecase=GetStoreStatusSnapshotUsecase(
            store_repo,
            insights_repository,
            savings_estimate_service,
        ),
        create_mobile_feedback_usecase=CreateMobileFeedbackUsecase(feedback_repository),
        get_mobile_recent_events_usecase=GetMobileRecentEventsUsecase(feedback_repository),
        get_mobile_settings_usecase=GetStoreSettingsUsecase(store_repo),
        update_mobile_business_hours_usecase=UpdateStoreBusinessHoursUsecase(store_repo),
        update_mobile_temperature_range_usecase=UpdateStoreTemperatureRangeUsecase(store_repo),
        list_dashboard_stores_usecase=list_dashboard_stores_usecase,
        get_dashboard_store_detail_usecase=GetStoreDetailUsecase(store_repo),
        get_dashboard_sensor_reading_logs_usecase=GetSensorReadingLogsUsecase(repo),
        get_dashboard_commands_logs_usecase=GetCommandsLogsUsecase(repo),
        dashboard_manual_control_usecase=ManualControlUsecase(repo, command_service),
        get_dashboard_savings_estimate_usecase=GetSavingsEstimateUsecase(
            insights_repository,
            savings_estimate_service,
        ),
        verify_admin_usecase=VerifyDashboardAdminUsecase(
            dashboard_token_verifier,
            dashboard_admin_repository,
            dev_mode=settings.enable_dev_dashboard_auth,
            allow_dev_mode=settings.allows_dev_dashboard_auth,
        ),
        list_dashboard_users_usecase=ListUsersUsecase(admin_user_repository),
        get_dashboard_user_usecase=GetUserUsecase(admin_user_repository),
        create_dashboard_user_usecase=CreateUserUsecase(admin_user_repository),
        update_dashboard_user_usecase=UpdateUserUsecase(admin_user_repository),
        suspend_dashboard_user_usecase=SuspendUserUsecase(admin_user_repository),
        list_dashboard_memberships_usecase=ListMembershipsUsecase(admin_membership_repository),
        create_dashboard_membership_usecase=CreateMembershipUsecase(admin_membership_repository),
        update_dashboard_membership_usecase=UpdateMembershipUsecase(admin_membership_repository),
        archive_dashboard_membership_usecase=ArchiveMembershipUsecase(admin_membership_repository),
        transfer_store_owner_usecase=TransferStoreOwnerUsecase(admin_membership_repository),
        create_aircon_usecase=CreateAirconUsecase(aircon_service),
        update_aircon_usecase=UpdateAirconUsecase(aircon_service),
        create_store_invitation_usecase=CreateStoreInvitationUsecase(member_repository),
        revoke_store_invitation_usecase=RevokeStoreInvitationUsecase(member_repository),
        list_aircons_with_nodes_usecase=ListAirconsWithNodesUsecase(aircon_service),
        get_aircon_detail_usecase=GetAirconDetailUsecase(aircon_service),
        delete_aircon_usecase=DeleteAirconUsecase(node_service, aircon_service),
        pair_nodes_with_aircon_usecase=PairNodesWithAirconUsecase(node_service),
        unpair_node_from_aircon_usecase=UnpairNodeFromAirconUsecase(node_service),
        list_hubs_usecase=ListHubsUsecase(hub_service),
        register_hub_usecase=RegisterHubUsecase(hub_service),
        get_hub_detail_usecase=GetHubDetailUsecase(hub_service),
        unregister_hub_usecase=UnregisterHubUsecase(hub_service),
        list_unassigned_nodes_usecase=ListUnassignedNodesUsecase(node_service),
        list_unregistered_hubs_usecase=ListUnregisteredHubsUsecase(hub_service),
        set_protocol_usecase=SetProtocolUsecase(
            node_config_service,
            command_service,
        ),
        set_interval_usecase=SetIntervalUsecase(
            node_config_service,
            command_service,
        ),
        reset_node_usecase=ResetNodeUsecase(
            node_config_service,
            command_service,
        ),
        reset_hub_usecase=ResetHubUsecase(
            node_config_service,
            command_service,
            hub_service,
        ),
        test_usecase=TestUsecase(command_service),
        api_key=settings.api_key or None,
        control_override_repository=control_override_repository,
        get_store_schedule_usecase=GetStoreScheduleUsecase(store_repo),
        save_store_schedule_usecase=SaveStoreScheduleUsecase(store_repo),
        get_control_status_usecase=GetControlStatusUsecase(
            override_repo=control_override_repository,
            zone_repository=control_zone_repository,
        ),
        manage_override_usecase=ManageOverrideUsecase(
            override_repo=control_override_repository,
            store_repository=store_repo,
        ),
        create_store_usecase=CreateStoreUsecase(store_repo),
        create_work_order_usecase=CreateWorkOrderUsecase(work_order_repo, device_repo, store_repo),
        list_work_orders_usecase=ListWorkOrdersUsecase(work_order_repo),
        get_work_order_detail_usecase=GetWorkOrderDetailUsecase(work_order_repo),
        complete_work_order_usecase=CompleteWorkOrderUsecase(work_order_repo),
        cancel_work_order_usecase=CancelWorkOrderUsecase(work_order_repo),
    )
