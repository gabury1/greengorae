"""common · Exception — 인프라 가용성 실패의 에러코드 카탈로그."""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class InfraErrorCode(BaseErrorCode):
    MQTT_NOT_CONNECTED = (HTTPStatus.SERVICE_UNAVAILABLE, "MQTT 브로커에 연결되지 않았습니다")
    DB_NOT_READY = (HTTPStatus.SERVICE_UNAVAILABLE, "데이터베이스가 준비되지 않았습니다")
    INTERNAL_ERROR = (HTTPStatus.INTERNAL_SERVER_ERROR, "내부 서버 오류가 발생했습니다")
