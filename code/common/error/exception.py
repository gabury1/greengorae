import enum
from dataclasses import dataclass
from http import HTTPStatus


class BasicErrorCode(enum.Enum):

    def __new__(cls, http_status: HTTPStatus, message: str):
        obj = object.__new__(cls)
        obj._value_ = (http_status, message)
        obj.http_status = http_status
        obj.message = message
        return obj


@dataclass
class AppException(Exception):
    error_code: BasicErrorCode

    @property
    def status(self) -> int:
        return self.error_code.http_status

    @property
    def message(self) -> str:
        return self.error_code.message

    def __str__(self) -> str:
        return f"[{self.status}] {self.message}"
