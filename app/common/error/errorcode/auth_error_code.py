"""common · Exception — 인증/인가(auth) 실패의 에러코드 카탈로그.

API 키·토큰·소셜 provider·세션 개통·refresh token 등 "이 요청자가 누구인가"를 확정하지
못했을 때의 거절 사유를 (HTTPStatus, 한국어 메시지) 쌍으로 한 자리에 모은다. HTTP로의 실제
번역은 인바운드 어댑터의 예외 핸들러 몫이다.

- 상태코드가 실패의 성격을 담는다 — 인증 실패=401, 권한 없음=403, 상태 충돌=409,
  잘못된 요청=400. 소비자가 이 값으로 처리를 가른다.
- 연결 키(초대) 발급·소비와 멤버십 불변식의 실패는 여기 없다.
  `errorcode.membership_error_code.MembershipErrorCode` 가 든다 — 던지는 자리가 membership
  갈래이고, 인증이 아니라 관계의 실패다.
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
    # 아래 셋 중 둘에는 `AUTH_` 접두가 없다. auth 와 membership 이 진짜로 나눠 쓰는 코드이기
    # 때문이다 — 회원 사용 가능 여부는 세션 개통(`session_gate_service`)과 초대 소비
    # (`redeem_store_invitation_usecase`)가 같이 묻고, 매장 활성 여부도 마찬가지다.
    # `AuthErrorCode` 에 두되 이름이 갈래를 거짓말하지 않게 한 자리다.
    # NOTE 복제해서 갈래를 가르지 마라 — 같은 조건이 여러 이름으로 나가면 소비자가 전부
    # 처리해야 한다.
    MEMBER_NOT_ALLOWED = (HTTPStatus.FORBIDDEN, "사용할 수 없는 회원입니다")
    AUTH_MEMBERSHIP_NOT_FOUND = (HTTPStatus.FORBIDDEN, "활성 매장 멤버십을 찾을 수 없습니다")
    STORE_NOT_ACTIVE = (HTTPStatus.FORBIDDEN, "활성 매장이 아닙니다")
    # NOTE 던지는 자리가 0인 이름을 이 카탈로그에 두지 않는다. 다음 사람이 빈 이름을
    # 채우려다 계약을 조용히 바꾼다 — 되살릴 일이 생기면 새로 세우는 쪽이 싸다.
    # 멤버십 유니크 위반(`uq_memberships_member_id_store_id`)은 여기가 아니라 정본 C 의
    # `except IntegrityError` 가 `MembershipErrorCode.MEMBERSHIP_CONFLICT` 로 옮긴다.
    AUTH_REFRESH_TOKEN_REVOKED = (HTTPStatus.UNAUTHORIZED, "폐기된 refresh token입니다")
    # 클라이언트 잘못이 아닌 서버 측 설정 미비(예: 서명 키·provider 시크릿 누락)라 500.
    AUTH_CONFIG_NOT_READY = (HTTPStatus.INTERNAL_SERVER_ERROR, "Auth 설정이 완료되지 않았습니다")
