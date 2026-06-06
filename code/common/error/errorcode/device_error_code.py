from http import HTTPStatus

from common.error.exception import BaseErrorCode


class DeviceErrorCode(BaseErrorCode):
    HUB_NOT_FOUND = (HTTPStatus.NOT_FOUND, "허브를 찾을 수 없습니다")
    DEVICE_NOT_FOUND = (HTTPStatus.NOT_FOUND, "디바이스를 찾을 수 없습니다")
