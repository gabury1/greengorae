import hmac

from fastapi import Depends, Header, Request

from app.common.container import AppContainer
from app.common.error import AppException, AuthErrorCode
from app.core.application import (
    CreateMobileFeedbackUsecase,
    CurrentSession,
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
from app.core.ports.dashboard_auth import DashboardAdminSession
from app.core.domain.services import CommandService, ReportService


def get_container(request: Request) -> AppContainer:
    return request.app.state.container


def get_report_service(request: Request) -> ReportService:
    return get_container(request).report_service


def get_command_service(request: Request) -> CommandService:
    return get_container(request).command_service


def get_hub_status_usecase(request: Request) -> HubStatusUsecase:
    return get_container(request).hub_status_usecase


def get_social_login_usecase(request: Request) -> SocialLoginUsecase:
    return get_container(request).social_login_usecase


def get_dev_auth_token_usecase(request: Request) -> DevAuthTokenUsecase:
    return get_container(request).dev_auth_token_usecase


def get_join_store_usecase(request: Request) -> JoinStoreUsecase:
    return get_container(request).join_store_usecase


def get_refresh_token_usecase(request: Request) -> RefreshTokenUsecase:
    return get_container(request).refresh_token_usecase


def get_logout_usecase(request: Request) -> LogoutUsecase:
    return get_container(request).logout_usecase


def get_current_session_usecase(request: Request) -> GetCurrentSessionUsecase:
    return get_container(request).get_current_session_usecase


def get_bearer_token(
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> str:
    if not authorization:
        raise AppException(AuthErrorCode.AUTH_TOKEN_MISSING)
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer":
        raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)
    token = token.strip()
    if not token:
        raise AppException(AuthErrorCode.AUTH_TOKEN_MISSING)
    return token


def get_current_session(
    request: Request,
    access_token: str = Depends(get_bearer_token),
) -> CurrentSession:
    return get_container(request).get_current_session_usecase.execute(access_token)


def get_mobile_home_usecase(request: Request) -> GetMobileHomeUsecase:
    return get_container(request).get_mobile_home_usecase


def get_create_mobile_feedback_usecase(request: Request) -> CreateMobileFeedbackUsecase:
    return get_container(request).create_mobile_feedback_usecase


def get_mobile_recent_events_usecase(request: Request) -> GetMobileRecentEventsUsecase:
    return get_container(request).get_mobile_recent_events_usecase


def get_mobile_settings_usecase(request: Request) -> GetMobileSettingsUsecase:
    return get_container(request).get_mobile_settings_usecase


def get_update_mobile_temperature_range_usecase(request: Request) -> UpdateMobileTemperatureRangeUsecase:
    return get_container(request).update_mobile_temperature_range_usecase


def get_update_mobile_business_hours_usecase(request: Request) -> UpdateMobileBusinessHoursUsecase:
    return get_container(request).update_mobile_business_hours_usecase


def get_dashboard_store_lists_usecase(request: Request) -> GetStoreListsUsecase:
    return get_container(request).get_dashboard_store_lists_usecase


def get_dashboard_store_detail_usecase(request: Request) -> GetStoreDetailUsecase:
    return get_container(request).get_dashboard_store_detail_usecase


def get_dashboard_sensor_reading_logs_usecase(request: Request) -> GetSensorReadingLogsUsecase:
    return get_container(request).get_dashboard_sensor_reading_logs_usecase


def get_dashboard_commands_logs_usecase(request: Request) -> GetCommandsLogsUsecase:
    return get_container(request).get_dashboard_commands_logs_usecase


def get_dashboard_manual_control_usecase(request: Request) -> ManualControlUsecase:
    return get_container(request).dashboard_manual_control_usecase


def get_dashboard_savings_estimate_usecase(request: Request) -> GetSavingsEstimateUsecase:
    return get_container(request).get_dashboard_savings_estimate_usecase


def get_verify_dashboard_admin_usecase(request: Request) -> VerifyDashboardAdminUsecase:
    return get_container(request).verify_dashboard_admin_usecase


def get_dashboard_admin_session(
    request: Request,
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> DashboardAdminSession:
    return get_container(request).verify_dashboard_admin_usecase.execute(authorization)


def get_test_usecase(request: Request) -> TestUsecase:
    return get_container(request).test_usecase


def get_api_key_verifier(request: Request, x_api_key: str = Header(None)):
    api_key = get_container(request).api_key
    if api_key:
        if not x_api_key or not hmac.compare_digest(x_api_key, api_key):
            raise AppException(AuthErrorCode.INVALID_API_KEY)


def get_required_api_key_verifier(request: Request, x_api_key: str = Header(None)):
    api_key = get_container(request).api_key
    if not api_key:
        raise AppException(AuthErrorCode.AUTH_CONFIG_NOT_READY)
    if not x_api_key or not hmac.compare_digest(x_api_key, api_key):
        raise AppException(AuthErrorCode.INVALID_API_KEY)
