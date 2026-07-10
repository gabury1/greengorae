import logging
from dataclasses import dataclass
from datetime import timedelta

from app.common.config import Settings
from app.core.adapters.inbound.control_scheduler import ControlScheduler
from app.core.adapters.inbound.mqtt_subscriber import MqttSubscriber
from app.core.adapters.outbound.jwt_auth_token_service import JwtAuthTokenService
from app.core.adapters.outbound.mqtt_publisher import MqttPublisher
from app.core.adapters.outbound.oauth_social_provider_verifier import OAuthSocialProviderVerifier
from app.core.adapters.outbound.postgres_device_repository import PostgresDeviceRepository
from app.core.adapters.outbound.postgres_dashboard_user_repository import PostgresDashboardUserRepository
from app.core.adapters.outbound.postgres_work_order_repository import PostgresWorkOrderRepository
from app.core.adapters.outbound.postgres_auth_repository import PostgresAuthRepository
from app.core.adapters.outbound.postgres_dashboard_admin_repository import PostgresDashboardAdminRepository
from app.core.adapters.outbound.postgres_repo import PostgresRepository
from app.core.adapters.outbound.not_configured_dashboard_token_verifier import NotConfiguredDashboardTokenVerifier
from app.core.adapters.outbound.supabase_dashboard_token_verifier import SupabaseDashboardTokenVerifier
from app.core.application import (
    ArchiveDashboardMembershipUsecase,
    CreateDashboardMembershipUsecase,
    CreateDashboardUserUsecase,
    CreateMobileFeedbackUsecase,
    CreateStoreUsecase,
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
    GetDashboardUserUsecase,
    GetHubDetailUsecase,
    GetSavingsEstimateUsecase,
    GetSensorReadingLogsUsecase,
    GetStoreDetailUsecase,
    GetStoreScheduleUsecase,
    ListStoresUsecase,
    GetMobileHomeUsecase,
    GetMobileRecentEventsUsecase,
    GetMobileSettingsUsecase,
    HubStatusUsecase,
    JoinStoreUsecase,
    ListAirconsWithNodesUsecase,
    ListDashboardMembershipsUsecase,
    ListDashboardUsersUsecase,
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
    SaveStoreScheduleUsecase,
    SocialLoginUsecase,
    SuspendDashboardUserUsecase,
    TestUsecase,
    TransferStoreOwnerUsecase,
    UnpairNodeFromAirconUsecase,
    UnregisterHubUsecase,
    UpdateAirconUsecase,
    UpdateDashboardMembershipUsecase,
    UpdateDashboardUserUsecase,
    UpdateMobileBusinessHoursUsecase,
    UpdateMobileTemperatureRangeUsecase,
    VerifyDashboardAdminUsecase,
)
from app.core.application.device import (
    ResetHubUsecase,
    ResetNodeUsecase,
    SetIntervalUsecase,
    SetProtocolUsecase,
)
from app.core.adapters.outbound.in_memory_controller_state_repository import (
    InMemoryControllerStateRepository,
)
from app.core.adapters.outbound.postgres_control_influence_repository import (
    PostgresControlInfluenceRepository,
)
from app.core.adapters.outbound.postgres_control_override_repository import (
    PostgresControlOverrideRepository,
)
from app.core.adapters.outbound.postgres_controller_state_repository import (
    PostgresControllerStateRepository,
)
from app.core.ports.control_influence_repository import ControlInfluenceRepository
from app.core.ports.control_override_repository import ControlOverrideRepository
from app.core.ports.controller_state_repository import ControllerStateRepository
from app.core.application.control import AutoControlUsecase
from app.core.application.control.rule_auto_control_usecase import RuleAutoControlUsecase
from app.core.application.control.scheduled_auto_control_usecase import ScheduledAutoControlUsecase
from app.core.adapters.outbound.in_memory_rule_control_state_repository import (
    InMemoryRuleControlStateRepository,
)
from app.core.adapters.outbound.postgres_rule_control_state_repository import (
    PostgresRuleControlStateRepository,
)
from app.core.domain.services.control_mapping import ControlMappingConfig
from app.core.domain.services import (
    AirconService,
    CommandService,
    DeviceRegistrationService,
    HubService,
    NodeConfigService,
    NodeService,
    ReportService,
)


_container_logger = logging.getLogger(__name__)


@dataclass
class AppContainer:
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
    get_mobile_home_usecase: GetMobileHomeUsecase
    create_mobile_feedback_usecase: CreateMobileFeedbackUsecase
    get_mobile_recent_events_usecase: GetMobileRecentEventsUsecase
    get_mobile_settings_usecase: GetMobileSettingsUsecase
    update_mobile_business_hours_usecase: UpdateMobileBusinessHoursUsecase
    update_mobile_temperature_range_usecase: UpdateMobileTemperatureRangeUsecase
    list_dashboard_stores_usecase: ListStoresUsecase
    get_dashboard_store_detail_usecase: GetStoreDetailUsecase
    get_dashboard_sensor_reading_logs_usecase: GetSensorReadingLogsUsecase
    get_dashboard_commands_logs_usecase: GetCommandsLogsUsecase
    dashboard_manual_control_usecase: ManualControlUsecase
    get_dashboard_savings_estimate_usecase: GetSavingsEstimateUsecase
    verify_dashboard_admin_usecase: VerifyDashboardAdminUsecase
    list_dashboard_users_usecase: ListDashboardUsersUsecase
    get_dashboard_user_usecase: GetDashboardUserUsecase
    create_dashboard_user_usecase: CreateDashboardUserUsecase
    update_dashboard_user_usecase: UpdateDashboardUserUsecase
    suspend_dashboard_user_usecase: SuspendDashboardUserUsecase
    list_dashboard_memberships_usecase: ListDashboardMembershipsUsecase
    create_dashboard_membership_usecase: CreateDashboardMembershipUsecase
    update_dashboard_membership_usecase: UpdateDashboardMembershipUsecase
    archive_dashboard_membership_usecase: ArchiveDashboardMembershipUsecase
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
    auto_control_usecase: AutoControlUsecase
    controller_state_repository: ControllerStateRepository
    scheduled_auto_control_usecase: ScheduledAutoControlUsecase
    control_scheduler: ControlScheduler
    control_override_repository: ControlOverrideRepository
    control_influence_repository: ControlInfluenceRepository
    get_store_schedule_usecase: GetStoreScheduleUsecase
    save_store_schedule_usecase: SaveStoreScheduleUsecase
    get_control_status_usecase: GetControlStatusUsecase
    manage_override_usecase: ManageOverrideUsecase
    create_store_usecase: CreateStoreUsecase


def build_app_container(settings: Settings) -> AppContainer:
    repo = PostgresRepository(
        settings.database_url,
        command_ack_ttl_seconds=settings.dashboard_command_ack_ttl_seconds,
        device_offline_threshold_seconds=settings.device_offline_threshold_seconds,
        hub_offline_threshold_seconds=settings.hub_offline_threshold_seconds,
    )
    try:
        repo.verify_ready()
    except Exception:
        _container_logger.exception("app container build failed", extra={"_obs": {
            "event": "app_container_build_failed", "log_group": "system",
            "payload": {"component": "repo.verify_ready"},
        }})
        raise
    publisher = MqttPublisher(settings.mqtt_broker_host, settings.mqtt_broker_port)
    subscriber = MqttSubscriber(settings.mqtt_broker_host, settings.mqtt_broker_port)
    device_repo = PostgresDeviceRepository(
        repo.engine,
        offline_threshold_seconds=settings.device_offline_threshold_seconds,
        hub_offline_threshold_seconds=settings.hub_offline_threshold_seconds,
    )
    device_registration = DeviceRegistrationService(device_repo)
    report_service = ReportService(repo=repo, device_registration=device_registration)
    command_service = CommandService(repo=repo, publisher=publisher)
    aircon_service = AirconService(device_repo)
    node_service = NodeService(device_repo)
    hub_service = HubService(device_repo)
    node_config_service = NodeConfigService()
    auth_repository = PostgresAuthRepository(
        settings.database_url,
        invite_code_hash_secret=settings.invite_code_hash_secret,
    )
    auth_token_service = JwtAuthTokenService(
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    social_provider_verifier = OAuthSocialProviderVerifier(settings=settings)
    access_token_ttl = timedelta(minutes=settings.access_token_ttl_minutes)
    refresh_token_ttl = timedelta(days=settings.refresh_token_ttl_days)
    join_store_token_ttl = timedelta(minutes=settings.join_store_token_ttl_minutes)
    dashboard_token_verifier = (
        SupabaseDashboardTokenVerifier(settings=settings)
        if settings.is_dashboard_supabase_auth_configured
        else NotConfiguredDashboardTokenVerifier()
    )
    work_order_repo = PostgresWorkOrderRepository(repo.engine)
    dashboard_admin_repository = PostgresDashboardAdminRepository(repo.engine)
    dashboard_user_repository = PostgresDashboardUserRepository(repo.engine)

    subscriber.on_report(report_service.process_report)
    subscriber.on_ack(command_service.process_ack)
    # 허브 heartbeat(hub_status) → 허브 last_seen_at 갱신.
    # upsert 재사용: ON CONFLICT는 last_seen/status/updated_at만 갱신하므로
    # 기존 name·firmware를 덮지 않고, 미등록 허브는 자동 등록되어 안 터진다.
    subscriber.on_hub_status(device_registration.upsert_hub)

    if settings.controller_state_backend == "postgres":
        controller_state_repository: ControllerStateRepository = PostgresControllerStateRepository(
            repo.engine, algorithm_id=settings.control_algorithm_id
        )
    else:
        controller_state_repository = InMemoryControllerStateRepository()

    control_override_repository: ControlOverrideRepository = PostgresControlOverrideRepository(
        repo.engine
    )
    control_influence_repository: ControlInfluenceRepository = PostgresControlInfluenceRepository(
        repo.engine
    )

    # Phase 1A 기본 제어 파라미터(전 매장 공통). Phase 2에서 control_policies로 대체.
    default_control_config = ControlMappingConfig(
        setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5,
    )
    auto_control_usecase = AutoControlUsecase(
        aircon_service=aircon_service,
        hub_service=hub_service,
        report_service=report_service,
        state_repo=controller_state_repository,
        command_service=command_service,
        config=default_control_config,
        store_repo=repo,
        override_repo=control_override_repository,
        influence_repo=control_influence_repository,
    )

    # 규칙 기반 자동제어 (control_algorithm_id=="rule"일 때 decide() 대신 사용).
    rule_state_repo = (
        PostgresRuleControlStateRepository(repo.engine)
        if settings.controller_state_backend == "postgres"
        else InMemoryRuleControlStateRepository()
    )
    rule_auto_control_usecase = RuleAutoControlUsecase(
        aircon_service=aircon_service,
        hub_service=hub_service,
        report_service=report_service,
        command_service=command_service,
        store_repo=repo,
        override_repo=control_override_repository,
        rule_state_repo=rule_state_repo,
        settings=settings,
    )
    active_control_usecase = (
        rule_auto_control_usecase
        if settings.control_algorithm_id == "rule"
        else auto_control_usecase
    )

    list_dashboard_stores_usecase = ListStoresUsecase(repo)
    scheduled_auto_control_usecase = ScheduledAutoControlUsecase(
        list_stores_usecase=list_dashboard_stores_usecase,
        auto_control_usecase=active_control_usecase,
        ambient_fallback=settings.control_ambient_fallback,
        store_allowlist=settings.control_store_allowlist_ids,
    )
    control_scheduler = ControlScheduler(
        usecase=scheduled_auto_control_usecase,
        interval_seconds=settings.control_interval_seconds,
    )

    return AppContainer(
        settings=settings,
        repo=repo,
        publisher=publisher,
        subscriber=subscriber,
        report_service=report_service,
        command_service=command_service,
        hub_status_usecase=HubStatusUsecase(command_service),
        social_login_usecase=SocialLoginUsecase(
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
        get_mobile_home_usecase=GetMobileHomeUsecase(repo),
        create_mobile_feedback_usecase=CreateMobileFeedbackUsecase(repo),
        get_mobile_recent_events_usecase=GetMobileRecentEventsUsecase(repo),
        get_mobile_settings_usecase=GetMobileSettingsUsecase(repo),
        update_mobile_business_hours_usecase=UpdateMobileBusinessHoursUsecase(repo),
        update_mobile_temperature_range_usecase=UpdateMobileTemperatureRangeUsecase(repo),
        list_dashboard_stores_usecase=list_dashboard_stores_usecase,
        get_dashboard_store_detail_usecase=GetStoreDetailUsecase(repo),
        get_dashboard_sensor_reading_logs_usecase=GetSensorReadingLogsUsecase(repo),
        get_dashboard_commands_logs_usecase=GetCommandsLogsUsecase(repo),
        dashboard_manual_control_usecase=ManualControlUsecase(repo, command_service),
        get_dashboard_savings_estimate_usecase=GetSavingsEstimateUsecase(repo),
        verify_dashboard_admin_usecase=VerifyDashboardAdminUsecase(
            dashboard_token_verifier,
            dashboard_admin_repository,
            dev_mode=settings.enable_dev_dashboard_auth,
            allow_dev_mode=settings.allows_dev_dashboard_auth,
        ),
        list_dashboard_users_usecase=ListDashboardUsersUsecase(dashboard_user_repository),
        get_dashboard_user_usecase=GetDashboardUserUsecase(dashboard_user_repository),
        create_dashboard_user_usecase=CreateDashboardUserUsecase(dashboard_user_repository),
        update_dashboard_user_usecase=UpdateDashboardUserUsecase(dashboard_user_repository),
        suspend_dashboard_user_usecase=SuspendDashboardUserUsecase(dashboard_user_repository),
        list_dashboard_memberships_usecase=ListDashboardMembershipsUsecase(dashboard_user_repository),
        create_dashboard_membership_usecase=CreateDashboardMembershipUsecase(dashboard_user_repository),
        update_dashboard_membership_usecase=UpdateDashboardMembershipUsecase(dashboard_user_repository),
        archive_dashboard_membership_usecase=ArchiveDashboardMembershipUsecase(dashboard_user_repository),
        transfer_store_owner_usecase=TransferStoreOwnerUsecase(dashboard_user_repository),
        create_aircon_usecase=CreateAirconUsecase(aircon_service),
        update_aircon_usecase=UpdateAirconUsecase(aircon_service),
        create_store_invitation_usecase=CreateStoreInvitationUsecase(auth_repository),
        revoke_store_invitation_usecase=RevokeStoreInvitationUsecase(auth_repository),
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
        set_protocol_usecase=SetProtocolUsecase(node_config_service, command_service, hub_service),
        set_interval_usecase=SetIntervalUsecase(node_config_service, command_service, hub_service),
        reset_node_usecase=ResetNodeUsecase(node_config_service, command_service, hub_service),
        reset_hub_usecase=ResetHubUsecase(node_config_service, command_service, hub_service),
        test_usecase=TestUsecase(command_service),
        api_key=settings.api_key or None,
        auto_control_usecase=auto_control_usecase,
        controller_state_repository=controller_state_repository,
        scheduled_auto_control_usecase=scheduled_auto_control_usecase,
        control_scheduler=control_scheduler,
        control_override_repository=control_override_repository,
        control_influence_repository=control_influence_repository,
        get_store_schedule_usecase=GetStoreScheduleUsecase(repo),
        save_store_schedule_usecase=SaveStoreScheduleUsecase(repo),
        get_control_status_usecase=GetControlStatusUsecase(
            override_repo=control_override_repository,
            state_repo=controller_state_repository,
            sensor_repo=repo,
        ),
        manage_override_usecase=ManageOverrideUsecase(
            override_repo=control_override_repository,
            sensor_repo=repo,
            state_repo=controller_state_repository,
        ),
        create_store_usecase=CreateStoreUsecase(repo),
        create_work_order_usecase=CreateWorkOrderUsecase(work_order_repo, device_repo),
        list_work_orders_usecase=ListWorkOrdersUsecase(work_order_repo),
        get_work_order_detail_usecase=GetWorkOrderDetailUsecase(work_order_repo),
        complete_work_order_usecase=CompleteWorkOrderUsecase(work_order_repo),
        cancel_work_order_usecase=CancelWorkOrderUsecase(work_order_repo),
    )
