from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class DeviceErrorCode(BaseErrorCode):
    HUB_NOT_FOUND = (HTTPStatus.NOT_FOUND, "허브를 찾을 수 없습니다")
    DEVICE_NOT_FOUND = (HTTPStatus.NOT_FOUND, "디바이스를 찾을 수 없습니다")
    UNSUPPORTED_PROTOCOL = (HTTPStatus.BAD_REQUEST, "지원하지 않는 프로토콜입니다")
    INTERVAL_OUT_OF_RANGE = (HTTPStatus.BAD_REQUEST, "리포트 주기가 허용 범위를 벗어났습니다")
    HUB_TIMEOUT = (HTTPStatus.GATEWAY_TIMEOUT, "허브 응답 타임아웃")
    NODE_NOT_CONNECTED = (HTTPStatus.NOT_FOUND, "허브에 연결된 노드가 아닙니다")
