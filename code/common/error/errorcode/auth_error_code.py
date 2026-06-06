from http import HTTPStatus

from common.error.exception import BasicErrorCode


class AuthErrorCode(BasicErrorCode):
    INVALID_API_KEY = (HTTPStatus.UNAUTHORIZED, "유효하지 않은 API 키입니다")
