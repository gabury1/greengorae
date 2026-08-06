"""인증/인가(auth) 실패 상황을 표준화한 에러 코드 카탈로그.

핵심 책임:
- 각 실패 케이스를 (HTTPStatus, 한국어 사용자 메시지) 튜플로 고정해,
  응답 상태·문구가 코드 전반에서 일관되도록 단일 출처(single source)를 제공.
- API 키/토큰/소셜 provider/세션 개통/refresh token 등 auth 흐름 전반의
  거절 사유를 하나의 열거형에 모아 둠.

여기 없는 것: 연결 키(초대) 발급·소비와 멤버십 불변식의 실패는
`errorcode.membership_error_code.MembershipErrorCode` 가 소유한다 — 던지는 자리가
membership 갈래라 2026-08-06 에 옮겼다.

주요 협력자:
- BaseErrorCode: 이름·상태·메시지를 담는 공통 에러 코드 기반 클래스(상속).
- http.HTTPStatus: 응답 상태코드 상수 출처.
- 인바운드 어댑터의 예외 핸들러가 이 코드를 HTTP 에러 응답으로 번역해 소비.
"""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class AuthErrorCode(BaseErrorCode):
    # 상태코드는 실패의 성격을 담는다: 인증 실패=401, 권한 없음=403,
    # 상태 충돌(이미 존재/사용됨)=409, 잘못된 요청=400. 소비 어댑터가
    # 이 값을 그대로 HTTP 응답에 실어 클라이언트 처리 분기를 가능케 함.
    INVALID_API_KEY = (HTTPStatus.UNAUTHORIZED, "유효하지 않은 API 키입니다")
    AUTH_NOT_IMPLEMENTED = (HTTPStatus.NOT_IMPLEMENTED, "Auth 구현이 아직 연결되지 않았습니다")
    # 501이 아닌 404: 개발용 토큰 발급 API를 "존재하지 않는 것처럼" 숨겨
    # 운영 환경에서 비활성 엔드포인트의 노출을 막기 위함.
    AUTH_DEV_TOKEN_DISABLED = (HTTPStatus.NOT_FOUND, "개발용 토큰 발급 API가 비활성화되어 있습니다")
    AUTH_TOKEN_MISSING = (HTTPStatus.UNAUTHORIZED, "인증 토큰이 필요합니다")
    AUTH_TOKEN_INVALID = (HTTPStatus.UNAUTHORIZED, "유효하지 않은 인증 토큰입니다")
    AUTH_TOKEN_EXPIRED = (HTTPStatus.UNAUTHORIZED, "인증 토큰이 만료되었습니다")
    AUTH_PROVIDER_UNSUPPORTED = (HTTPStatus.BAD_REQUEST, "지원하지 않는 소셜 로그인 provider입니다")
    PROVIDER_CREDENTIAL_INVALID = (HTTPStatus.UNAUTHORIZED, "소셜 로그인 인증 정보 검증에 실패했습니다")
    # 이 둘에는 `AUTH_` 접두가 없다(2026-08-06 에 걷었다). auth 와 membership 이 진짜로
    # 나눠 쓰는 코드라 — 회원 사용 가능 여부는 세션 개통(`session_gate_service`)과 초대
    # 소비(`redeem_store_invitation_usecase`)가 같이 묻고, 매장 활성 여부도 마찬가지다 —
    # `AuthErrorCode` 에 남기되 이름이 갈래를 거짓말하지 않게 했다. 복제해서 갈래를 가르지
    # 마라: 같은 조건을 여러 이름으로 감싸던 것을 Enum 하나로 모은 직후다(`bc79e6b`).
    MEMBER_NOT_ALLOWED = (HTTPStatus.FORBIDDEN, "사용할 수 없는 회원입니다")
    AUTH_MEMBERSHIP_NOT_FOUND = (HTTPStatus.FORBIDDEN, "활성 매장 멤버십을 찾을 수 없습니다")
    STORE_NOT_ACTIVE = (HTTPStatus.FORBIDDEN, "활성 매장이 아닙니다")
    # NOTE 초대(`AUTH_INVITE_*`) 4종은 2026-08-06 에 `MembershipErrorCode.INVITE_*` 로 옮겼다.
    # 던지는 자리가 전부 membership 갈래(초대 소비 유즈케이스·`StoreInvitation` 엔티티·초대
    # 저장소)였다 — 인증이 아니라 관계의 실패다.
    #
    # 같은 판에 `AUTH_MEMBER_ALREADY_HAS_STORE`(409 "이미 이 매장에 연결된 회원입니다")를
    # 걷었다(은수 결정). 던지는 자리가 0이었다 — 그 코드를 내던 구 원자
    # `StoreInvitationRepository.redeem` 의 `_is_membership_uniqueness_integrity_error` 가
    # 소비 조율이 usecase 로 올라가면서 어댑터와 함께 걷혔고, 같은 유니크 위반
    # (`uq_memberships_member_id_store_id`)은 이제 정본 C 의 `except IntegrityError` 가
    # `MembershipErrorCode.MEMBERSHIP_CONFLICT` 로 옮긴다. 같은 매장 재가입은 충돌이 아니라
    # 재활성(200)이 됐다 — `tests/integration/test_dashboard_invitation_api_db.py` 의 I-7 이
    # 그 계약 변경을 적는다. 던지는 자리가 0인 이름을 카탈로그에 두면 다음 사람이 그것을
    # 채우려다 계약을 조용히 바꾼다(`MembershipGrantService.promote_to_owner` 가 `from_member_id`
    # 를 안 두는 이유와 같다). 되살릴 일이 생기면 새로 세우는 쪽이 싸다.
    AUTH_REFRESH_TOKEN_REVOKED = (HTTPStatus.UNAUTHORIZED, "폐기된 refresh token입니다")
    # 클라이언트 잘못이 아닌 서버 측 설정 미비(예: 서명 키·provider 시크릿 누락)라 500.
    AUTH_CONFIG_NOT_READY = (HTTPStatus.INTERNAL_SERVER_ERROR, "Auth 설정이 완료되지 않았습니다")
