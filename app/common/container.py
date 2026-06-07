from dataclasses import dataclass
from datetime import timedelta

from app.common.config import Settings
from app.core.adapters.inbound.mqtt_subscriber import MqttSubscriber
from app.core.adapters.outbound.jwt_auth_token_service import JwtAuthTokenService
from app.core.adapters.outbound.mqtt_publisher import MqttPublisher
from app.core.adapters.outbound.oauth_social_provider_verifier import OAuthSocialProviderVerifier
from app.core.adapters.outbound.postgres_auth_repository import PostgresAuthRepository
from app.core.adapters.outbound.postgres_dashboard_admin_repository import PostgresDashboardAdminRepository
from app.core.adapters.outbound.postgres_repo import PostgresRepository
from app.core.adapters.outbound.supabase_dashboard_token_verifier import SupabaseDashboardTokenVerifier
from app.core.application import (
    CreateMobileFeedbackUsecase,
    DevAuthTokenUsecase,
    GetCommandsLogsUsecase,
    GetCurrentSessionUsecase,
    GetSavingsEstimateUsecase,
    GetSensorReadingLogsUsecase,
    GetStoreDetailUsecase,
    GetStoreListsUsecase,
    GetMobileHomeUsecase,
    GetMobileRecentEventsUsecase,
    GetMobileSettingsUsecase,
    HubStatusUsecase,
    JoinStoreUsecase,
    LogoutUsecase,
    ManualControlUsecase,
    RefreshTokenUsecase,
    SocialLoginUsecase,
    TestUsecase,
    UpdateMobileBusinessHoursUsecase,
    UpdateMobileTemperatureRangeUsecase,
    VerifyDashboardAdminUsecase,
)
from app.core.domain.services import CommandService, ReportService


@dataclass
class AppContainer:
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
    update_mobile_temperature_range_usecase: UpdateMobileTemperatureRangeUsecase
    update_mobile_business_hours_usecase: UpdateMobileBusinessHoursUsecase
    get_dashboard_store_lists_usecase: GetStoreListsUsecase
    get_dashboard_store_detail_usecase: GetStoreDetailUsecase
    get_dashboard_sensor_reading_logs_usecase: GetSensorReadingLogsUsecase
    get_dashboard_commands_logs_usecase: GetCommandsLogsUsecase
    dashboard_manual_control_usecase: ManualControlUsecase
    get_dashboard_savings_estimate_usecase: GetSavingsEstimateUsecase
    verify_dashboard_admin_usecase: VerifyDashboardAdminUsecase
    test_usecase: TestUsecase
    api_key: str | None


def build_app_container(settings: Settings) -> AppContainer:
    repo = PostgresRepository(settings.database_url)
    repo.verify_ready()
    publisher = MqttPublisher(settings.mqtt_broker_host, settings.mqtt_broker_port)
    subscriber = MqttSubscriber(settings.mqtt_broker_host, settings.mqtt_broker_port)
    report_service = ReportService(repo=repo)
    command_service = CommandService(repo=repo, publisher=publisher)
    auth_repository = PostgresAuthRepository(
        settings.database_url,
        invite_code_hash_secret=settings.invite_code_hash_secret,
    )
    auth_token_service = JwtAuthTokenService(
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    social_provider_verifier = OAuthSocialProviderVerifier()
    access_token_ttl = timedelta(minutes=settings.access_token_ttl_minutes)
    refresh_token_ttl = timedelta(days=settings.refresh_token_ttl_days)
    join_store_token_ttl = timedelta(minutes=settings.join_store_token_ttl_minutes)
    dashboard_token_verifier = SupabaseDashboardTokenVerifier(
        settings.supabase_project_url,
        settings.supabase_anon_key,
        settings.supabase_jwt_issuer,
        settings.supabase_jwt_audience,
    )
    dashboard_admin_repository = PostgresDashboardAdminRepository(repo.engine)

    subscriber.on_report(report_service.process_report)
    subscriber.on_ack(command_service.process_ack)

    return AppContainer(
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
        update_mobile_temperature_range_usecase=UpdateMobileTemperatureRangeUsecase(repo),
        update_mobile_business_hours_usecase=UpdateMobileBusinessHoursUsecase(repo),
        get_dashboard_store_lists_usecase=GetStoreListsUsecase(repo),
        get_dashboard_store_detail_usecase=GetStoreDetailUsecase(repo),
        get_dashboard_sensor_reading_logs_usecase=GetSensorReadingLogsUsecase(repo),
        get_dashboard_commands_logs_usecase=GetCommandsLogsUsecase(repo),
        dashboard_manual_control_usecase=ManualControlUsecase(repo, command_service),
        get_dashboard_savings_estimate_usecase=GetSavingsEstimateUsecase(repo),
        verify_dashboard_admin_usecase=VerifyDashboardAdminUsecase(
            dashboard_token_verifier,
            dashboard_admin_repository,
        ),
        test_usecase=TestUsecase(command_service),
        api_key=settings.api_key or None,
    )
