import hmac

from fastapi import Request, Header

from app.common.error import AppException, AuthErrorCode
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
from app.core.domain.services import ReportService, CommandService


def get_report_service(request: Request) -> ReportService:
    return request.app.state.report_service


def get_command_service(request: Request) -> CommandService:
    return request.app.state.command_service


def get_hub_status_usecase(request: Request) -> HubStatusUsecase:
    return request.app.state.hub_status_usecase


def get_social_login_usecase(request: Request) -> SocialLoginUsecase:
    return request.app.state.social_login_usecase


def get_join_store_usecase(request: Request) -> JoinStoreUsecase:
    return request.app.state.join_store_usecase


def get_refresh_token_usecase(request: Request) -> RefreshTokenUsecase:
    return request.app.state.refresh_token_usecase


def get_logout_usecase(request: Request) -> LogoutUsecase:
    return request.app.state.logout_usecase


def get_current_session_usecase(request: Request) -> GetCurrentSessionUsecase:
    return request.app.state.get_current_session_usecase


def get_mobile_home_usecase(request: Request) -> GetMobileHomeUsecase:
    return request.app.state.get_mobile_home_usecase


def get_create_mobile_feedback_usecase(request: Request) -> CreateMobileFeedbackUsecase:
    return request.app.state.create_mobile_feedback_usecase


def get_mobile_recent_events_usecase(request: Request) -> GetMobileRecentEventsUsecase:
    return request.app.state.get_mobile_recent_events_usecase


def get_mobile_settings_usecase(request: Request) -> GetMobileSettingsUsecase:
    return request.app.state.get_mobile_settings_usecase


def get_update_mobile_temperature_range_usecase(request: Request) -> UpdateMobileTemperatureRangeUsecase:
    return request.app.state.update_mobile_temperature_range_usecase


def get_update_mobile_business_hours_usecase(request: Request) -> UpdateMobileBusinessHoursUsecase:
    return request.app.state.update_mobile_business_hours_usecase


def get_dashboard_store_lists_usecase(request: Request) -> GetStoreListsUsecase:
    return request.app.state.get_dashboard_store_lists_usecase


def get_dashboard_store_detail_usecase(request: Request) -> GetStoreDetailUsecase:
    return request.app.state.get_dashboard_store_detail_usecase


def get_dashboard_sensor_reading_logs_usecase(request: Request) -> GetSensorReadingLogsUsecase:
    return request.app.state.get_dashboard_sensor_reading_logs_usecase


def get_dashboard_commands_logs_usecase(request: Request) -> GetCommandsLogsUsecase:
    return request.app.state.get_dashboard_commands_logs_usecase


def get_dashboard_manual_control_usecase(request: Request) -> ManualControlUsecase:
    return request.app.state.dashboard_manual_control_usecase


def get_dashboard_savings_estimate_usecase(request: Request) -> GetSavingsEstimateUsecase:
    return request.app.state.get_dashboard_savings_estimate_usecase


def get_test_usecase(request: Request) -> TestUsecase:
    return request.app.state.test_usecase


def get_api_key_verifier(request: Request, x_api_key: str = Header(None)):
    api_key = request.app.state.api_key
    if api_key:
        if not x_api_key or not hmac.compare_digest(x_api_key, api_key):
            raise AppException(AuthErrorCode.INVALID_API_KEY)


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


def get_create_aircon_usecase(request: Request) -> CreateAirconUsecase:
    return request.app.state.create_aircon_usecase


def get_list_aircons_usecase(request: Request) -> ListAirconsUsecase:
    return request.app.state.list_aircons_usecase


def get_aircon_detail_usecase(request: Request) -> GetAirconDetailUsecase:
    return request.app.state.get_aircon_detail_usecase


def get_delete_aircon_usecase(request: Request) -> DeleteAirconUsecase:
    return request.app.state.delete_aircon_usecase


def get_pair_nodes_usecase(request: Request) -> PairNodesUsecase:
    return request.app.state.pair_nodes_usecase


def get_unpair_node_usecase(request: Request) -> UnpairNodeUsecase:
    return request.app.state.unpair_node_usecase


def get_list_hubs_usecase(request: Request) -> ListHubsUsecase:
    return request.app.state.list_hubs_usecase


def get_register_hub_usecase(request: Request) -> RegisterHubUsecase:
    return request.app.state.register_hub_usecase


def get_hub_detail_usecase(request: Request) -> GetHubDetailUsecase:
    return request.app.state.get_hub_detail_usecase


def get_unregister_hub_usecase(request: Request) -> UnregisterHubUsecase:
    return request.app.state.unregister_hub_usecase


def get_list_unassigned_nodes_usecase(request: Request) -> ListUnassignedNodesUsecase:
    return request.app.state.list_unassigned_nodes_usecase


def get_list_unregistered_hubs_usecase(request: Request) -> ListUnregisteredHubsUsecase:
    return request.app.state.list_unregistered_hubs_usecase


def get_set_protocol_usecase(request: Request) -> SetProtocolUsecase:
    return request.app.state.set_protocol_usecase


def get_set_interval_usecase(request: Request) -> SetIntervalUsecase:
    return request.app.state.set_interval_usecase


def get_reset_node_usecase(request: Request) -> ResetNodeUsecase:
    return request.app.state.reset_node_usecase


def get_reset_hub_usecase(request: Request) -> ResetHubUsecase:
    return request.app.state.reset_hub_usecase
