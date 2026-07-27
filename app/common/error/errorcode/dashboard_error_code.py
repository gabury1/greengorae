"""대시보드(greengorae-dashboard) 관련 실패의 에러코드 카탈로그.

핵심 책임:
- 각 실패 상황을 (HTTPStatus, 한글 메시지) 쌍으로 한 곳에 열거해, 유스케이스나
  인바운드 어댑터가 예외를 던질 때 참조할 단일 출처(single source of truth)를 제공.
- BaseErrorCode를 상속해 공통 에러 표현/직렬화 규약을 그대로 따른다.

주요 협력자:
- app.common.error.error_code.BaseErrorCode — 에러코드 기반 클래스(값 구조·동작 계약).
- http.HTTPStatus — 각 에러의 표준 HTTP 상태 매핑.

주의: STORE_NOT_FOUND·AIRCON_NOT_FOUND·HUB_NOT_FOUND·NODE_NOT_FOUND·STORE_NOT_CONNECTABLE·
      INVITATION_RATE_LIMITED는 여기 있던 것이 각각 store_error_code.StoreErrorCode ·
      device_error_code.DeviceErrorCode · member_error_code.MemberErrorCode로 옮겨갔다(D-통일).
      저장소·도메인서비스가 채널 이름이 붙은 이 카탈로그를 던지면 안쪽이 바깥 채널의 어휘를
      아는 셈이 되므로, 도메인이 소유하는 실패는 도메인 카탈로그에만 두고 여기는 Dashboard
      채널 전용 실패(DASHBOARD_ 접두 다수 + work_order 등 이 채널 고유 어휘)만 남긴다.

      HUB_ALREADY_REGISTERED·HUB_NOT_UNREGISTERED·NODE_ALREADY_PAIRED·NODE_TYPE_MISMATCH·
      NODE_NOT_IN_STORE·PAIR_EMPTY_REQUEST·PAIR_DUPLICATE_NODE_TYPE는 hub_service·
      pairing_service(도메인 서비스)가 던지던 것을 device_error_code.DeviceErrorCode로
      옮겼다(D-auth) — 도메인 서비스가 채널 카탈로그를 던지면 안쪽이 바깥 채널 어휘를 아는
      셈이 되기 때문. 이름은 그대로 유지했다 — error_handler.py가 응답 code로 enum 멤버
      이름을 그대로 싣으므로, 이름을 바꾸면 그 순간 API 계약이 깨진다(카탈로그를 옮기는 것과
      이름을 바꾸는 것은 다르다).
"""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class DashboardErrorCode(BaseErrorCode):
    DASHBOARD_NOT_IMPLEMENTED = (HTTPStatus.NOT_IMPLEMENTED, "Dashboard API 구현이 아직 연결되지 않았습니다")
    DASHBOARD_STORE_NOT_FOUND = (HTTPStatus.NOT_FOUND, "Dashboard 매장을 찾을 수 없습니다")
    DASHBOARD_AIRCON_NOT_FOUND = (HTTPStatus.NOT_FOUND, "Dashboard 에어컨 제어 대상을 찾을 수 없습니다")
    DASHBOARD_INVALID_PERIOD = (HTTPStatus.BAD_REQUEST, "지원하지 않는 Dashboard 조회 기간입니다")
    DASHBOARD_INVALID_CONTROL_PAYLOAD = (HTTPStatus.BAD_REQUEST, "유효하지 않은 Dashboard 제어 payload입니다")
    DASHBOARD_UNAUTHORIZED = (HTTPStatus.UNAUTHORIZED, "Dashboard 인증이 필요합니다")
    DASHBOARD_FORBIDDEN = (HTTPStatus.FORBIDDEN, "Dashboard 접근 권한이 없습니다")
    DASHBOARD_AUTH_NOT_CONFIGURED = (HTTPStatus.INTERNAL_SERVER_ERROR, "Dashboard 인증 설정이 없습니다")
    DASHBOARD_AIRCON_NAME_TAKEN = (HTTPStatus.CONFLICT, "이미 매장에서 사용 중인 에어컨 이름입니다")
    WORK_ORDER_NOT_FOUND = (HTTPStatus.NOT_FOUND, "설치 작업을 찾을 수 없습니다")
    WORK_ORDER_ALREADY_CLOSED = (HTTPStatus.CONFLICT, "이미 완료 또는 취소된 설치 작업입니다")
    WORK_ORDER_EMPTY_DEVICES = (HTTPStatus.UNPROCESSABLE_ENTITY, "설치할 장치가 없습니다")
    WORK_ORDER_DEVICE_NOT_IN_STORE = (HTTPStatus.UNPROCESSABLE_ENTITY, "해당 매장 소속이 아닌 장치입니다")
    DASHBOARD_USER_NOT_FOUND = (HTTPStatus.NOT_FOUND, "회원을 찾을 수 없습니다")
    DASHBOARD_USER_EMAIL_TAKEN = (HTTPStatus.CONFLICT, "이미 사용 중인 회원 이메일입니다")
    DASHBOARD_INVALID_USER_PAYLOAD = (HTTPStatus.UNPROCESSABLE_ENTITY, "유효하지 않은 회원 요청입니다")
    DASHBOARD_MEMBERSHIP_NOT_FOUND = (HTTPStatus.NOT_FOUND, "멤버십을 찾을 수 없습니다")
    DASHBOARD_MEMBERSHIP_CONFLICT = (HTTPStatus.CONFLICT, "멤버십 상태 전이를 완료할 수 없습니다")
    # 활성 멤버십이 있는데 역할만 바꾸려 할 때: 중복 멤버십 생성 대신 수정/이전 경로로 유도.
    DASHBOARD_ACTIVE_MEMBERSHIP_ROLE_CONFLICT = (
        HTTPStatus.CONFLICT,
        "이미 활성 멤버십이 있습니다. 역할 변경은 멤버십 수정 또는 owner 이전을 사용하세요",
    )
    DASHBOARD_MEMBER_ALREADY_ACTIVE_IN_STORE = (
        HTTPStatus.CONFLICT,
        "회원은 이미 다른 매장에 활성 멤버십이 있습니다",
    )
    # 매장에 owner가 0명이 되는 상황 방지 — 마지막 owner 제거/강등 차단(불변식 보호).
    DASHBOARD_LAST_OWNER_FORBIDDEN = (
        HTTPStatus.CONFLICT,
        "매장의 마지막 owner는 제거하거나 강등할 수 없습니다",
    )
    DASHBOARD_OWNER_TRANSFER_CONFLICT = (HTTPStatus.CONFLICT, "owner 이전을 완료할 수 없습니다")
    # 관리자가 실수로 자신의 접근권을 끊어 잠기는(self-lockout) 것을 막는 안전장치.
    DASHBOARD_SELF_LOCKOUT_FORBIDDEN = (
        HTTPStatus.FORBIDDEN,
        "자기 자신의 Dashboard 관리자 접근을 끊을 수 없습니다",
    )
