from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class MobileErrorCode(BaseErrorCode):
    MOBILE_NOT_IMPLEMENTED = (HTTPStatus.NOT_IMPLEMENTED, "Mobile API 구현이 아직 연결되지 않았습니다")
