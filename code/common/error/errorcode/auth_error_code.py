from http import HTTPStatus

from common.error.error_code import BaseErrorCode


class AuthErrorCode(BaseErrorCode):
    INVALID_API_KEY = (HTTPStatus.UNAUTHORIZED, "유효하지 않은 API 키입니다")
