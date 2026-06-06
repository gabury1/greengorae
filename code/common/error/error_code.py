import enum
from http import HTTPStatus


class BaseErrorCode(enum.Enum):

    def __new__(cls, http_status: HTTPStatus, message: str):
        obj = object.__new__(cls)
        obj._value_ = (http_status, message)
        obj.http_status = http_status
        obj.message = message
        return obj
