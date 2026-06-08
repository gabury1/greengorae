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
from app.core.application.dashboard import (
    CreateAirconUsecase,
    DeleteAirconUsecase,
    GetAirconDetailUsecase,
    GetHubDetailUsecase,
    ListAirconsUsecase,
    ListHubsUsecase,
    ListUnassignedNodesUsecase,
    ListUnregisteredHubsUsecase,
    PairNodesUsecase,
    RegisterHubUsecase,
    UnpairNodeUsecase,
    UnregisterHubUsecase,
)
from app.core.application.device import (
    ResetHubUsecase,
    ResetNodeUsecase,
    SetIntervalUsecase,
    SetProtocolUsecase,
)
from app.core.adapters.outbound.device_repo import DeviceRepositoryImpl
from app.core.domain.services.aircon_service import AirconService
from app.core.domain.services.device_registration_service import DeviceRegistrationService
from app.core.domain.services.hub_service import HubService
from app.core.domain.services.node_service import NodeService
from app.core.domain.services.node_config_service import NodeConfigService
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
    device_repo = DeviceRepositoryImpl(repo.engine)
    device_registration = DeviceRegistrationService(device_repo)
    report_service = ReportService(repo=repo, device_registration=device_registration)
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

    # --- 디바이스 관리 DI ---
    aircon_service = AirconService(device_repo)
    node_service = NodeService(device_repo)
    hub_service = HubService(device_repo)
    node_config_service = NodeConfigService()

    app.state.create_aircon_usecase = CreateAirconUsecase(aircon_service)
    app.state.list_aircons_usecase = ListAirconsUsecase(aircon_service)
    app.state.get_aircon_detail_usecase = GetAirconDetailUsecase(aircon_service)
    app.state.delete_aircon_usecase = DeleteAirconUsecase(node_service, aircon_service)
    app.state.pair_nodes_usecase = PairNodesUsecase(node_service)
    app.state.unpair_node_usecase = UnpairNodeUsecase(node_service)
    app.state.list_hubs_usecase = ListHubsUsecase(hub_service)
    app.state.register_hub_usecase = RegisterHubUsecase(hub_service)
    app.state.get_hub_detail_usecase = GetHubDetailUsecase(hub_service)
    app.state.unregister_hub_usecase = UnregisterHubUsecase(hub_service)
    app.state.list_unassigned_nodes_usecase = ListUnassignedNodesUsecase(node_service)
    app.state.list_unregistered_hubs_usecase = ListUnregisteredHubsUsecase(hub_service)
    app.state.set_protocol_usecase = SetProtocolUsecase(node_config_service, command_service)
    app.state.set_interval_usecase = SetIntervalUsecase(node_config_service, command_service)
    app.state.reset_node_usecase = ResetNodeUsecase(node_config_service, command_service)
    app.state.reset_hub_usecase = ResetHubUsecase(node_config_service, command_service)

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
