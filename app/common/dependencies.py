"""common · Container — 조립된 그래프를 라우터에게 꺼내 주는 배선 표면.

`container.py` 가 기동 때 만들어 둔 것을 `request.app.state.container` 에서 꺼내
`Depends(...)` 가 받을 수 있는 모양으로 돌려준다. 여기서 객체를 만들지 않는다 — 조립은
저쪽, 꺼내 주는 일만 이쪽이다. 그렇게 갈라야 기동 조립이 프레임워크를 모른 채로 남는다.
provider 말고 인증 게이트(bearer 토큰 파싱·세션 해석·API 키 검증)도 여기 산다: 라우트
선언에 걸리는 것이라 같은 `Depends` 표면을 탄다.

- **fastapi 결합이 여기서 끝난다.** 프레임워크를 아는 배선은 이 파일까지고, 안쪽으로
  새지 않는다.
- outbound 어댑터 구현을 직접 import 하지 않는다. 구체는 컨테이너 경유로만 해석한다 —
  여기서 또 만들면 배선이 두 벌이 된다.
- API 키 게이트가 두 벌이고 **뜻이 다르다** — `get_api_key_verifier` 는 키 미설정 시
  통과시키고(fail-open), `get_required_api_key_verifier` 는 거부한다(fail-closed).
  보안이 켜져야 하는 자리에 앞엣것을 걸면 무방비로 열린다.

주요 협력자: `AppContainer`(배선된 것 전부) · app.core.application 유스케이스 ·
app.core.ports.DashboardSession(계약 타입) · `AppException`+`AuthErrorCode`(인증 실패 봉투).
"""

import hmac

from fastapi import Depends, Header, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.common.container import AppContainer
from app.common.error import AppException, AuthErrorCode
from app.core.application import (
    ArchiveMembershipUsecase,
    CreateFeedbackUsecase,
    CreateMembershipUsecase,
    MobileSession,
    DevAuthTokenUsecase,
    CancelWorkOrderUsecase,
    CompleteWorkOrderUsecase,
    AssignHubUsecase,
    CreateAirconUsecase,
    CreateStoreInvitationUsecase,
    CreateWorkOrderUsecase,
    DeleteAirconUsecase,
    GetAirconDetailUsecase,
    GetCommandsLogsUsecase,
    GetControlStatusUsecase,
    ResolveMobileSessionUsecase,
    GetMemberUsecase,
    GetHubDetailUsecase,
    GetSensorReadingLogsUsecase,
    GetWorkOrderDetailUsecase,
    GetRecentEventsUsecase,
    HubStatusUsecase,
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
    LogoutUsecase,
    ManualControlUsecase,
    PairNodesWithAirconUsecase,
    RefreshTokenUsecase,
    RegisterDeviceUsecase,
    RestoreDeviceUsecase,
    RetireDeviceUsecase,
    RevokeStoreInvitationUsecase,
    SocialLoginUsecase,
    SuspendMemberUsecase,
    TestUsecase,
    TransferStoreOwnerUsecase,
    UnassignHubUsecase,
    UnpairNodeFromAirconUsecase,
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
    PlaceNodeOnHubUsecase,
    UnplaceNodeFromHubUsecase,
    SyncHubWhitelistUsecase,
    GetHubWhitelistUsecase,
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
from app.core.application.device import (
    ResetHubUsecase,
    ResetNodeUsecase,
    SetIntervalUsecase,
    SetProtocolUsecase,
)
from app.core.ports.external.dashboard_auth import DashboardSession
from app.core.domain.services import CommandService


# 모든 provider의 뿌리: request에 실려온 조합 루트(AppContainer)를 꺼낸다.
# 여기서만 컨테이너를 만지고, 아래 함수들은 전부 이걸 경유해 구체 구현을 해석한다.
def get_container(request: Request) -> AppContainer:
    return request.app.state.container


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


def resolve_mobile_session_usecase(request: Request) -> ResolveMobileSessionUsecase:
    return get_container(request).resolve_mobile_session_usecase


def get_bearer_token(
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> str:
    # 순수 헤더→토큰 번역. 스킴 대소문자 무시하고 "Bearer <token>" 형태만 통과.
    # 실패는 프레임워크 기본 403이 아니라 우리 AuthErrorCode envelope으로 통일한다.
    if not authorization:
        raise AppException(AuthErrorCode.AUTH_TOKEN_MISSING)
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer":
        raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)
    token = token.strip()
    if not token:  # "Bearer " 뒤가 공백뿐인 경우도 미싱으로 취급
        raise AppException(AuthErrorCode.AUTH_TOKEN_MISSING)
    return token


def get_current_session(
    request: Request,
    access_token: str = Depends(get_bearer_token),
) -> MobileSession:
    return get_container(request).resolve_mobile_session_usecase.execute(access_token=access_token)


def get_current_settings_session(
    request: Request,
    access_token: str = Depends(get_bearer_token),
) -> MobileSession:
    # 설정 화면 전용: 매장이 비활성(inactive)이어도 세션을 허용한다.
    # 일반 세션과 달리 여기서만 allow_inactive_store=True 로 게이트를 완화.
    return get_container(request).resolve_mobile_session_usecase.execute(
        access_token=access_token,
        allow_inactive_store=True,
    )


def get_mobile_home_usecase(request: Request) -> GetMobileHomeUsecase:
    return get_container(request).get_mobile_home_usecase


def get_create_feedback_usecase(request: Request) -> CreateFeedbackUsecase:
    return get_container(request).create_feedback_usecase


def get_recent_events_usecase(request: Request) -> GetRecentEventsUsecase:
    return get_container(request).get_recent_events_usecase


def get_mobile_settings_usecase(request: Request) -> GetStoreSettingsUsecase:
    return get_container(request).get_mobile_settings_usecase


def get_update_mobile_business_hours_usecase(request: Request) -> UpdateStoreBusinessHoursUsecase:
    return get_container(request).update_mobile_business_hours_usecase


def get_update_mobile_temperature_range_usecase(request: Request) -> UpdateStoreTemperatureRangeUsecase:
    return get_container(request).update_mobile_temperature_range_usecase


def get_mobile_list_zones_usecase(request: Request) -> ListZonesUsecase:
    """점주 앱 존 목록 유즈케이스 — 대시보드(`get_list_zones_usecase`)와 **같은 인스턴스**다.

    NOTE 컨테이너에 모바일용 필드를 따로 두지 않는다. 이 조회는 두 채널에서 차이가 0이라
    (`ListZonesUsecase.execute` 가 세션을 아예 모른다) 같은 것을 두 번 조립할 이유가 없다.
    그런데도 provider 를 가르는 것은 이 레포가 **라우터 표면마다 하나씩** 두기 때문이다 —
    실측으로도 두 라우터가 함께 무는 팩토리가 하나도 없다. 하나를 나눠 물면 테스트에서 한
    채널을 대역으로 갈아 끼울 때 다른 채널까지 함께 갈린다.
    """
    return get_container(request).list_zones_usecase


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


def get_manual_control_usecase(request: Request) -> ManualControlUsecase:
    return get_container(request).manual_control_usecase


def get_list_dashboard_members_usecase(request: Request) -> ListMembersUsecase:
    return get_container(request).list_dashboard_users_usecase


def get_dashboard_user_usecase(request: Request) -> GetMemberUsecase:
    return get_container(request).get_dashboard_user_usecase


def get_update_dashboard_member_usecase(request: Request) -> UpdateMemberUsecase:
    return get_container(request).update_dashboard_user_usecase


def get_suspend_dashboard_member_usecase(request: Request) -> SuspendMemberUsecase:
    return get_container(request).suspend_dashboard_user_usecase


def get_list_dashboard_memberships_usecase(request: Request) -> ListMembershipsUsecase:
    return get_container(request).list_dashboard_memberships_usecase


def get_create_dashboard_membership_usecase(request: Request) -> CreateMembershipUsecase:
    return get_container(request).create_dashboard_membership_usecase


def get_update_dashboard_membership_usecase(request: Request) -> UpdateMembershipUsecase:
    return get_container(request).update_dashboard_membership_usecase


def get_archive_dashboard_membership_usecase(request: Request) -> ArchiveMembershipUsecase:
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


# 관리자 권한 확인용 엔드포인트
# 현재는 모두 데브모드로 통과시키고 있으나, 추후 실제 인증 로직으로 교체 필요.
def get_dashboard_admin_session(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Security(dashboard_bearer_scheme),
) -> DashboardSession:
    # HTTPBearer가 이미 스킴을 파싱했다. 추출된 토큰 문자열만 유스케이스에 넘긴다.
    # 자격 없으면(헤더 부재·비-Bearer·빈 토큰) None을 넘겨 인증 판단(401)은
    # dev_mode 분기 뒤의 유스케이스에 위임한다 — 여기서 raise하면 dev_mode 우회가 죽는다.
    access_token = credentials.credentials if credentials else None
    return get_container(request).resolve_dashboard_session_usecase.execute(access_token=access_token)


def get_test_usecase(request: Request) -> TestUsecase:
    return get_container(request).test_usecase


def get_api_key_verifier(request: Request, x_api_key: str = Header(None)):
    # 선택적(optional) API 키 게이트: 컨테이너에 키가 설정된 경우에만 검증한다.
    # 키 미설정 환경(로컬 등)에선 통과시켜 개발 편의를 준다.
    # compare_digest — 타이밍 공격 방지용 상수시간 비교.
    api_key = get_container(request).api_key
    if api_key:
        if not x_api_key or not hmac.compare_digest(x_api_key, api_key):
            raise AppException(AuthErrorCode.INVALID_API_KEY)


def get_required_api_key_verifier(request: Request, x_api_key: str = Header(None)):
    # 필수(required) API 키 게이트: 키 미설정이면 통과가 아니라 설정 오류로 거부한다
    # (보안이 켜져야 할 엔드포인트가 무방비로 열리는 사고를 막는 fail-closed).
    api_key = get_container(request).api_key
    if not api_key:
        raise AppException(AuthErrorCode.AUTH_CONFIG_NOT_READY)
    if not x_api_key or not hmac.compare_digest(x_api_key, api_key):
        raise AppException(AuthErrorCode.INVALID_API_KEY)


def get_register_device_usecase(request: Request) -> RegisterDeviceUsecase:
    return get_container(request).register_device_usecase


def get_list_devices_usecase(request: Request) -> ListDevicesUsecase:
    return get_container(request).list_devices_usecase


def get_update_device_usecase(request: Request) -> UpdateDeviceUsecase:
    return get_container(request).update_device_usecase


def get_delete_device_usecase(request: Request) -> DeleteDeviceUsecase:
    return get_container(request).delete_device_usecase


def get_retire_device_usecase(request: Request) -> RetireDeviceUsecase:
    return get_container(request).retire_device_usecase


def get_restore_device_usecase(request: Request) -> RestoreDeviceUsecase:
    return get_container(request).restore_device_usecase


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


def get_create_zone_usecase(request: Request) -> CreateZoneUsecase:
    return get_container(request).create_zone_usecase


def get_list_zones_usecase(request: Request) -> ListZonesUsecase:
    return get_container(request).list_zones_usecase


def get_zone_detail_usecase(request: Request) -> GetZoneDetailUsecase:
    return get_container(request).get_zone_detail_usecase


def get_update_zone_usecase(request: Request) -> UpdateZoneUsecase:
    return get_container(request).update_zone_usecase


def get_delete_zone_usecase(request: Request) -> DeleteZoneUsecase:
    return get_container(request).delete_zone_usecase


def get_assign_aircon_to_zone_usecase(request: Request) -> AssignAirconToZoneUsecase:
    return get_container(request).assign_aircon_to_zone_usecase


def get_detach_aircon_from_zone_usecase(request: Request) -> DetachAirconFromZoneUsecase:
    return get_container(request).detach_aircon_from_zone_usecase


def get_zone_schedule_usecase(request: Request) -> GetZoneScheduleUsecase:
    return get_container(request).get_zone_schedule_usecase


def get_zone_readings_usecase(request: Request) -> GetZoneReadingsUsecase:
    return get_container(request).get_zone_readings_usecase


def get_zone_setpoint_history_usecase(request: Request) -> GetZoneSetpointHistoryUsecase:
    return get_container(request).get_zone_setpoint_history_usecase


def get_save_zone_schedule_usecase(request: Request) -> SaveZoneScheduleUsecase:
    return get_container(request).save_zone_schedule_usecase


def get_expand_feedback_usecase(request: Request) -> ExpandFeedbackUsecase:
    return get_container(request).expand_feedback_usecase


def get_list_zone_schedule_changes_usecase(request: Request) -> ListZoneScheduleChangesUsecase:
    """시간표 변경 추적 목록 유즈케이스.

    NOTE **이력 포트 둘(`ZoneScheduleChangeRepository` · `ZoneScheduleChangeQueries`)에는
    provider 가 없다.** 그 둘을 쓰는 자리가 유즈케이스 안이고(피드백 반영 · 확장 ·
    시간표 저장 · 이 목록), 라우터가 포트를 직접 받는 창구가 하나도 없기
    때문이다 — 점유자 없는 표면을 미리 열지 않는다(형제
    `get_set_zone_operation_mode_usecase` 와 같은 자리).
    """
    return get_container(request).list_zone_schedule_changes_usecase


def get_set_zone_operation_mode_usecase(request: Request) -> SetZoneOperationModeUsecase:
    """존 운영 모드 전환 유즈케이스.

    NOTE **모드 포트 둘(`ZoneOperationModeRepository` · `ZoneModeQueries`)에는 provider 가
    없다.** 그 둘을 쓰는 자리가 유즈케이스 안이고(모드 전환 · 존 목록 배지), 라우터가
    포트를 직접 받는 창구가 하나도 없기 때문이다 — 점유자 없는 표면을 미리 열지 않는다.
    """
    return get_container(request).set_zone_operation_mode_usecase


def get_list_hubs_usecase(request: Request) -> ListHubsUsecase:
    return get_container(request).list_hubs_usecase


def get_assign_hub_usecase(request: Request) -> AssignHubUsecase:
    return get_container(request).assign_hub_usecase


def get_hub_detail_usecase(request: Request) -> GetHubDetailUsecase:
    return get_container(request).get_hub_detail_usecase


def get_unassign_hub_usecase(request: Request) -> UnassignHubUsecase:
    return get_container(request).unassign_hub_usecase


def get_place_node_on_hub_usecase(request: Request) -> PlaceNodeOnHubUsecase:
    return get_container(request).place_node_on_hub_usecase


def get_unplace_node_from_hub_usecase(request: Request) -> UnplaceNodeFromHubUsecase:
    return get_container(request).unplace_node_from_hub_usecase


def get_sync_hub_whitelist_usecase(request: Request) -> SyncHubWhitelistUsecase:
    return get_container(request).sync_hub_whitelist_usecase


def get_get_hub_whitelist_usecase(request: Request) -> GetHubWhitelistUsecase:
    return get_container(request).get_hub_whitelist_usecase


def get_list_unassigned_nodes_usecase(request: Request) -> ListUnassignedNodesUsecase:
    return get_container(request).list_unassigned_nodes_usecase


def get_list_unassigned_hubs_usecase(request: Request) -> ListUnassignedHubsUsecase:
    return get_container(request).list_unassigned_hubs_usecase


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
