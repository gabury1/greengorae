from dataclasses import dataclass

from app.common.config import Settings
from app.core.adapters.inbound.mqtt_subscriber import MqttSubscriber
from app.core.adapters.outbound.mqtt_publisher import MqttPublisher
from app.core.adapters.outbound.postgres_repo import PostgresRepository
from app.core.application import (
    CreateMobileFeedbackUsecase,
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
    test_usecase: TestUsecase
    api_key: str | None


def build_app_container(settings: Settings) -> AppContainer:
    repo = PostgresRepository(settings.database_url)
    repo.verify_ready()
    publisher = MqttPublisher(settings.mqtt_broker_host, settings.mqtt_broker_port)
    subscriber = MqttSubscriber(settings.mqtt_broker_host, settings.mqtt_broker_port)
    report_service = ReportService(repo=repo)
    command_service = CommandService(repo=repo, publisher=publisher)

    subscriber.on_report(report_service.process_report)
    subscriber.on_ack(command_service.process_ack)

    return AppContainer(
        repo=repo,
        publisher=publisher,
        subscriber=subscriber,
        report_service=report_service,
        command_service=command_service,
        hub_status_usecase=HubStatusUsecase(command_service),
        social_login_usecase=SocialLoginUsecase(),
        join_store_usecase=JoinStoreUsecase(),
        refresh_token_usecase=RefreshTokenUsecase(),
        logout_usecase=LogoutUsecase(),
        get_current_session_usecase=GetCurrentSessionUsecase(),
        get_mobile_home_usecase=GetMobileHomeUsecase(),
        create_mobile_feedback_usecase=CreateMobileFeedbackUsecase(repo),
        get_mobile_recent_events_usecase=GetMobileRecentEventsUsecase(),
        get_mobile_settings_usecase=GetMobileSettingsUsecase(repo),
        update_mobile_temperature_range_usecase=UpdateMobileTemperatureRangeUsecase(repo),
        update_mobile_business_hours_usecase=UpdateMobileBusinessHoursUsecase(),
        get_dashboard_store_lists_usecase=GetStoreListsUsecase(repo),
        get_dashboard_store_detail_usecase=GetStoreDetailUsecase(repo),
        get_dashboard_sensor_reading_logs_usecase=GetSensorReadingLogsUsecase(repo),
        get_dashboard_commands_logs_usecase=GetCommandsLogsUsecase(repo),
        dashboard_manual_control_usecase=ManualControlUsecase(),
        get_dashboard_savings_estimate_usecase=GetSavingsEstimateUsecase(),
        test_usecase=TestUsecase(command_service),
        api_key=settings.api_key or None,
    )
