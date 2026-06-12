from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class AuthErrorCode(BaseErrorCode):
    INVALID_API_KEY = (HTTPStatus.UNAUTHORIZED, "유효하지 않은 API 키입니다")
    AUTH_NOT_IMPLEMENTED = (HTTPStatus.NOT_IMPLEMENTED, "Auth 구현이 아직 연결되지 않았습니다")
    AUTH_DEV_TOKEN_DISABLED = (HTTPStatus.NOT_FOUND, "개발용 토큰 발급 API가 비활성화되어 있습니다")
    AUTH_TOKEN_MISSING = (HTTPStatus.UNAUTHORIZED, "인증 토큰이 필요합니다")
    AUTH_TOKEN_INVALID = (HTTPStatus.UNAUTHORIZED, "유효하지 않은 인증 토큰입니다")
    AUTH_TOKEN_EXPIRED = (HTTPStatus.UNAUTHORIZED, "인증 토큰이 만료되었습니다")
    AUTH_PROVIDER_UNSUPPORTED = (HTTPStatus.BAD_REQUEST, "지원하지 않는 소셜 로그인 provider입니다")
    PROVIDER_CREDENTIAL_INVALID = (HTTPStatus.UNAUTHORIZED, "소셜 로그인 인증 정보 검증에 실패했습니다")
    AUTH_MEMBER_NOT_ALLOWED = (HTTPStatus.FORBIDDEN, "사용할 수 없는 회원입니다")
    AUTH_MEMBER_ALREADY_HAS_STORE = (HTTPStatus.CONFLICT, "이미 연결된 매장이 있습니다")
    AUTH_MEMBERSHIP_NOT_FOUND = (HTTPStatus.FORBIDDEN, "활성 매장 멤버십을 찾을 수 없습니다")
    AUTH_STORE_NOT_ACTIVE = (HTTPStatus.FORBIDDEN, "활성 매장이 아닙니다")
    AUTH_INVITE_INVALID = (HTTPStatus.BAD_REQUEST, "유효하지 않은 초대코드입니다")
    AUTH_INVITE_EXPIRED = (HTTPStatus.BAD_REQUEST, "만료된 초대코드입니다")
    AUTH_INVITE_REVOKED = (HTTPStatus.BAD_REQUEST, "취소된 초대코드입니다")
    AUTH_INVITE_ALREADY_USED = (HTTPStatus.CONFLICT, "이미 사용된 초대코드입니다")
    AUTH_REFRESH_TOKEN_REVOKED = (HTTPStatus.UNAUTHORIZED, "폐기된 refresh token입니다")
    AUTH_CONFIG_NOT_READY = (HTTPStatus.INTERNAL_SERVER_ERROR, "Auth 설정이 완료되지 않았습니다")
