import hmac

from fastapi import Depends, Header, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.common.container import AppContainer
from app.common.error import AppException, AuthErrorCode
from app.core.application import (
    ArchiveDashboardMembershipUsecase,
    CreateMobileFeedbackUsecase,
    CreateDashboardMembershipUsecase,
    CreateDashboardUserUsecase,
    CurrentSession,
    DevAuthTokenUsecase,
    CancelWorkOrderUsecase,
    CompleteWorkOrderUsecase,
    CreateAirconUsecase,
    CreateStoreInvitationUsecase,
    CreateWorkOrderUsecase,
    DeleteAirconUsecase,
    GetAirconDetailUsecase,
    GetCommandsLogsUsecase,
    GetControlStatusUsecase,
    GetCurrentSessionUsecase,
    GetDashboardUserUsecase,
    GetHubDetailUsecase,
    GetSavingsEstimateUsecase,
    GetSensorReadingLogsUsecase,
    GetWorkOrderDetailUsecase,
    GetMobileRecentEventsUsecase,
    HubStatusUsecase,
    JoinStoreUsecase,
    ListAirconsWithNodesUsecase,
    ListDashboardMembershipsUsecase,
    ListDashboardUsersUsecase,
    ListHubsUsecase,
    ListUnassignedNodesUsecase,
    ListUnregisteredHubsUsecase,
    ListWorkOrdersUsecase,
    LogoutUsecase,
    ManageOverrideUsecase,
    ManualControlUsecase,
    PairNodesWithAirconUsecase,
    RefreshTokenUsecase,
    RegisterHubUsecase,
    RevokeStoreInvitationUsecase,
    SocialLoginUsecase,
    SuspendDashboardUserUsecase,
    TestUsecase,
    TransferStoreOwnerUsecase,
    UnpairNodeFromAirconUsecase,
    UnregisterHubUsecase,
    UpdateAirconUsecase,
    UpdateDashboardMembershipUsecase,
    UpdateDashboardUserUsecase,
    VerifyDashboardAdminUsecase,
)
from app.core.application.store import (
    CreateStoreUsecase,
    GetMobileHomeUsecase,
    GetMobileSettingsUsecase,
    GetStoreDetailUsecase,
    GetStoreScheduleUsecase,
    ListStoresUsecase,
    SaveStoreScheduleUsecase,
    UpdateMobileBusinessHoursUsecase,
    UpdateMobileTemperatureRangeUsecase,
)
from app.core.application.device import (
    ResetHubUsecase,
    ResetNodeUsecase,
    SetIntervalUsecase,
    SetProtocolUsecase,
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


def get_current_settings_session(
    request: Request,
    access_token: str = Depends(get_bearer_token),
) -> CurrentSession:
    return get_container(request).get_current_session_usecase.execute(
        access_token,
        allow_inactive_store=True,
    )


def get_mobile_home_usecase(request: Request) -> GetMobileHomeUsecase:
    return get_container(request).get_mobile_home_usecase


def get_create_mobile_feedback_usecase(request: Request) -> CreateMobileFeedbackUsecase:
    return get_container(request).create_mobile_feedback_usecase


def get_mobile_recent_events_usecase(request: Request) -> GetMobileRecentEventsUsecase:
    return get_container(request).get_mobile_recent_events_usecase


def get_mobile_settings_usecase(request: Request) -> GetMobileSettingsUsecase:
    return get_container(request).get_mobile_settings_usecase


def get_update_mobile_business_hours_usecase(request: Request) -> UpdateMobileBusinessHoursUsecase:
    return get_container(request).update_mobile_business_hours_usecase


def get_update_mobile_temperature_range_usecase(request: Request) -> UpdateMobileTemperatureRangeUsecase:
    return get_container(request).update_mobile_temperature_range_usecase


def get_dashboard_list_stores_usecase(request: Request) -> ListStoresUsecase:
    return get_container(request).list_dashboard_stores_usecase


def get_create_store_usecase(request: Request) -> CreateStoreUsecase:
    return get_container(request).create_store_usecase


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


def get_list_dashboard_users_usecase(request: Request) -> ListDashboardUsersUsecase:
    return get_container(request).list_dashboard_users_usecase


def get_dashboard_user_usecase(request: Request) -> GetDashboardUserUsecase:
    return get_container(request).get_dashboard_user_usecase


def get_create_dashboard_user_usecase(request: Request) -> CreateDashboardUserUsecase:
    return get_container(request).create_dashboard_user_usecase


def get_update_dashboard_user_usecase(request: Request) -> UpdateDashboardUserUsecase:
    return get_container(request).update_dashboard_user_usecase


def get_suspend_dashboard_user_usecase(request: Request) -> SuspendDashboardUserUsecase:
    return get_container(request).suspend_dashboard_user_usecase


def get_list_dashboard_memberships_usecase(request: Request) -> ListDashboardMembershipsUsecase:
    return get_container(request).list_dashboard_memberships_usecase


def get_create_dashboard_membership_usecase(request: Request) -> CreateDashboardMembershipUsecase:
    return get_container(request).create_dashboard_membership_usecase


def get_update_dashboard_membership_usecase(request: Request) -> UpdateDashboardMembershipUsecase:
    return get_container(request).update_dashboard_membership_usecase


def get_archive_dashboard_membership_usecase(request: Request) -> ArchiveDashboardMembershipUsecase:
    return get_container(request).archive_dashboard_membership_usecase


def get_transfer_store_owner_usecase(request: Request) -> TransferStoreOwnerUsecase:
    return get_container(request).transfer_store_owner_usecase


# Swagger UI 자물쇠/Authorize 버튼용 보안 스키마.
# auto_error=False — 토큰 부재 시 FastAPI 기본 403 대신 우리 401 envelope을 유지한다.
dashboard_bearer_scheme = HTTPBearer(
    auto_error=False,
    scheme_name="DashboardBearer",
    description="대시보드 관리자 액세스 토큰",
)


def get_dashboard_admin_session(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Security(dashboard_bearer_scheme),
) -> DashboardAdminSession:
    authorization = f"Bearer {credentials.credentials}" if credentials else None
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


def get_create_aircon_usecase(request: Request) -> CreateAirconUsecase:
    return get_container(request).create_aircon_usecase


def get_update_aircon_usecase(request: Request) -> UpdateAirconUsecase:
    return get_container(request).update_aircon_usecase


def get_create_store_invitation_usecase(request: Request) -> CreateStoreInvitationUsecase:
    return get_container(request).create_store_invitation_usecase


def get_revoke_store_invitation_usecase(request: Request) -> RevokeStoreInvitationUsecase:
    return get_container(request).revoke_store_invitation_usecase


def get_list_aircons_with_nodes_usecase(request: Request) -> ListAirconsWithNodesUsecase:
    return get_container(request).list_aircons_with_nodes_usecase


def get_aircon_detail_usecase(request: Request) -> GetAirconDetailUsecase:
    return get_container(request).get_aircon_detail_usecase


def get_delete_aircon_usecase(request: Request) -> DeleteAirconUsecase:
    return get_container(request).delete_aircon_usecase


def get_pair_nodes_with_aircon_usecase(request: Request) -> PairNodesWithAirconUsecase:
    return get_container(request).pair_nodes_with_aircon_usecase


def get_unpair_node_from_aircon_usecase(request: Request) -> UnpairNodeFromAirconUsecase:
    return get_container(request).unpair_node_from_aircon_usecase


def get_list_hubs_usecase(request: Request) -> ListHubsUsecase:
    return get_container(request).list_hubs_usecase


def get_register_hub_usecase(request: Request) -> RegisterHubUsecase:
    return get_container(request).register_hub_usecase


def get_hub_detail_usecase(request: Request) -> GetHubDetailUsecase:
    return get_container(request).get_hub_detail_usecase


def get_unregister_hub_usecase(request: Request) -> UnregisterHubUsecase:
    return get_container(request).unregister_hub_usecase


def get_list_unassigned_nodes_usecase(request: Request) -> ListUnassignedNodesUsecase:
    return get_container(request).list_unassigned_nodes_usecase


def get_list_unregistered_hubs_usecase(request: Request) -> ListUnregisteredHubsUsecase:
    return get_container(request).list_unregistered_hubs_usecase


def get_create_work_order_usecase(request: Request) -> CreateWorkOrderUsecase:
    return get_container(request).create_work_order_usecase


def get_list_work_orders_usecase(request: Request) -> ListWorkOrdersUsecase:
    return get_container(request).list_work_orders_usecase


def get_work_order_detail_usecase(request: Request) -> GetWorkOrderDetailUsecase:
    return get_container(request).get_work_order_detail_usecase


def get_complete_work_order_usecase(request: Request) -> CompleteWorkOrderUsecase:
    return get_container(request).complete_work_order_usecase


def get_cancel_work_order_usecase(request: Request) -> CancelWorkOrderUsecase:
    return get_container(request).cancel_work_order_usecase


def get_set_protocol_usecase(request: Request) -> SetProtocolUsecase:
    return get_container(request).set_protocol_usecase


def get_set_interval_usecase(request: Request) -> SetIntervalUsecase:
    return get_container(request).set_interval_usecase


def get_reset_node_usecase(request: Request) -> ResetNodeUsecase:
    return get_container(request).reset_node_usecase


def get_reset_hub_usecase(request: Request) -> ResetHubUsecase:
    return get_container(request).reset_hub_usecase


def get_get_store_schedule_usecase(request: Request) -> GetStoreScheduleUsecase:
    return get_container(request).get_store_schedule_usecase


def get_save_store_schedule_usecase(request: Request) -> SaveStoreScheduleUsecase:
    return get_container(request).save_store_schedule_usecase


def get_get_control_status_usecase(request: Request) -> GetControlStatusUsecase:
    return get_container(request).get_control_status_usecase


def get_manage_override_usecase(request: Request) -> ManageOverrideUsecase:
    return get_container(request).manage_override_usecase
