import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.common.config import Settings
from app.core.domain.services import ReportService, CommandService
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
from app.core.adapters.outbound.postgres_repo import PostgresRepository
from app.core.adapters.outbound.mqtt_publisher import MqttPublisher
from app.core.adapters.inbound.mqtt_subscriber import MqttSubscriber
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.common.error.error_handler import register_error_handlers

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings()

    repo = PostgresRepository(settings.database_url)
    repo.verify_ready()
    publisher = MqttPublisher(settings.mqtt_broker_host, settings.mqtt_broker_port)
    subscriber = MqttSubscriber(settings.mqtt_broker_host, settings.mqtt_broker_port)
    report_service = ReportService(repo=repo)
    command_service = CommandService(repo=repo, publisher=publisher)

    subscriber.on_report(report_service.process_report)
    subscriber.on_ack(command_service.process_ack)

    app.state.report_service = report_service
    app.state.command_service = command_service
    app.state.hub_status_usecase = HubStatusUsecase(command_service)
    app.state.social_login_usecase = SocialLoginUsecase()
    app.state.join_store_usecase = JoinStoreUsecase()
    app.state.refresh_token_usecase = RefreshTokenUsecase()
    app.state.logout_usecase = LogoutUsecase()
    app.state.get_current_session_usecase = GetCurrentSessionUsecase()
    app.state.get_mobile_home_usecase = GetMobileHomeUsecase()
    app.state.create_mobile_feedback_usecase = CreateMobileFeedbackUsecase()
    app.state.get_mobile_recent_events_usecase = GetMobileRecentEventsUsecase()
    app.state.get_mobile_settings_usecase = GetMobileSettingsUsecase()
    app.state.update_mobile_temperature_range_usecase = UpdateMobileTemperatureRangeUsecase()
    app.state.update_mobile_business_hours_usecase = UpdateMobileBusinessHoursUsecase()
    app.state.get_dashboard_store_lists_usecase = GetStoreListsUsecase()
    app.state.get_dashboard_store_detail_usecase = GetStoreDetailUsecase()
    app.state.get_dashboard_sensor_reading_logs_usecase = GetSensorReadingLogsUsecase()
    app.state.get_dashboard_commands_logs_usecase = GetCommandsLogsUsecase()
    app.state.dashboard_manual_control_usecase = ManualControlUsecase()
    app.state.get_dashboard_savings_estimate_usecase = GetSavingsEstimateUsecase()
    app.state.test_usecase = TestUsecase(command_service)
    app.state.api_key = settings.api_key or None

    for attempt in range(10):
        try:
            await publisher.connect()
            break
        except Exception as e:
            logger.warning("MQTT connect attempt %d/10 failed: %s", attempt + 1, e)
            await asyncio.sleep(2)
    else:
        raise RuntimeError("Failed to connect to MQTT broker after 10 attempts")

    sub_task = asyncio.create_task(subscriber.run())
    logger.info("MQTT connected: %s:%d", settings.mqtt_broker_host, settings.mqtt_broker_port)
    yield
    sub_task.cancel()
    try:
        await sub_task
    except asyncio.CancelledError:
        pass
    await publisher.disconnect()


app = FastAPI(title="Tempio API", lifespan=lifespan)
register_error_handlers(app)
app.include_router(api_v1_router)
