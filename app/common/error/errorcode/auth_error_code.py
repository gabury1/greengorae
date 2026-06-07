from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class AuthErrorCode(BaseErrorCode):
    INVALID_API_KEY = (HTTPStatus.UNAUTHORIZED, "유효하지 않은 API 키입니다")
    AUTH_NOT_IMPLEMENTED = (HTTPStatus.NOT_IMPLEMENTED, "Auth 구현이 아직 연결되지 않았습니다")
