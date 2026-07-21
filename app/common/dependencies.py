# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Common · 크로스커팅 (DI 배선 / 조합 루트)   [폴더: app/common]
# 왜 이 레이어인가: 이 파일은 자기 비즈니스 로직이 없다. FastAPI의 Depends/Security 훅에
#   물릴 provider 함수들을 정의해, AppContainer(조합 루트)가 이미 조립해둔 유스케이스·도메인
#   서비스 인스턴스를 request.app.state에서 꺼내 라우터에 주입한다. 즉 "어떤 유스케이스를
#   어떤 엔드포인트에 꽂을지"를 배선하는 크로스커팅 배선표이지, 특정 레이어의 알맹이가 아니다.
#   (bearer 파싱·API 키 검증 같은 얇은 인증 게이트도 여기서 프레임워크 훅으로 노출한다.)
# 의존 규칙: 조합 루트/배선이므로 안쪽(application·ports·domain)과 프레임워크(fastapi)를
#   동시에 알아도 되는 특권 지점. 단, 여전히 outbound 어댑터 구현(sqlalchemy/mqtt/http
#   client 등)을 직접 import하면 안 되고 반드시 컨테이너 경유로만 구체 구현을 만진다.
# 경계 점검: ✅ import는 fastapi, app.common.container(조합 루트), app.core.application·
#   app.core.ports·app.core.domain.services(안쪽 계약/유스케이스)뿐 — outbound 어댑터
#   구체 클래스(DB/MQTT/HTTP 구현)를 직접 참조하지 않고 전부 get_container(...) 를 거쳐
#   해석한다. domain/application을 프레임워크로 오염시키지도 않는다(오염은 이 배선층에만 격리).
# ═══════════════════════════════════════════════════════
"""FastAPI 의존성 주입 배선 모듈.

목적: HTTP 라우터가 `Depends(...)`로 요청할 유스케이스·도메인 서비스·인증 게이트를
provider 함수로 노출한다. 실제 객체 생성은 하지 않고, 조합 루트인 AppContainer가
`request.app.state.container`에 미리 조립해둔 싱글턴을 꺼내 반환하는 얇은 어댑터일 뿐이다.

핵심 책임:
- 유스케이스/도메인 서비스 provider: 컨테이너에서 인스턴스를 조회해 타입 힌트와 함께 주입.
- 인증 게이트: bearer 토큰 파싱(get_bearer_token), 세션 해석(get_current_session*),
  대시보드 관리자 세션(get_dashboard_admin_session), API 키 검증(get_*api_key_verifier).

주요 협력자: AppContainer(모든 usecase/service 보유), app.core.application 유스케이스들,
app.core.ports.DashboardAdminSession(계약 타입), app.core.domain.services(Command/Report),
AppException+AuthErrorCode(인증 실패 시 우리 에러 envelope).
"""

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
from app.core.ports.dashboard_auth import DashboardAdminSession
from app.core.domain.services import CommandService, ReportService


# 모든 provider의 뿌리: request에 실려온 조합 루트(AppContainer)를 꺼낸다.
# 여기서만 컨테이너를 만지고, 아래 함수들은 전부 이걸 경유해 구체 구현을 해석한다.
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
) -> CurrentSession:
    return get_container(request).get_current_session_usecase.execute(access_token)


def get_current_settings_session(
    request: Request,
    access_token: str = Depends(get_bearer_token),
) -> CurrentSession:
    # 설정 화면 전용: 매장이 비활성(inactive)이어도 세션을 허용한다.
    # 일반 세션과 달리 여기서만 allow_inactive_store=True 로 게이트를 완화.
    return get_container(request).get_current_session_usecase.execute(
        access_token,
        allow_inactive_store=True,
    )


def get_mobile_home_usecase(request: Request) -> GetStoreStatusSnapshotUsecase:
    return get_container(request).get_mobile_home_usecase


def get_create_mobile_feedback_usecase(request: Request) -> CreateMobileFeedbackUsecase:
    return get_container(request).create_mobile_feedback_usecase


def get_mobile_recent_events_usecase(request: Request) -> GetMobileRecentEventsUsecase:
    return get_container(request).get_mobile_recent_events_usecase


def get_mobile_settings_usecase(request: Request) -> GetStoreSettingsUsecase:
    return get_container(request).get_mobile_settings_usecase


def get_update_mobile_business_hours_usecase(request: Request) -> UpdateStoreBusinessHoursUsecase:
    return get_container(request).update_mobile_business_hours_usecase


def get_update_mobile_temperature_range_usecase(request: Request) -> UpdateStoreTemperatureRangeUsecase:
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
    # Security 스키마가 파싱한 credentials를 다시 "Bearer <token>" 문자열로 재조립해
    # 유스케이스에 넘긴다(유스케이스 인터페이스가 raw Authorization 헤더를 기대하므로).
    # 자격 없으면 None을 넘겨 인증 판단은 유스케이스에 위임한다.
    authorization = f"Bearer {credentials.credentials}" if credentials else None
    return get_container(request).verify_dashboard_admin_usecase.execute(authorization)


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
