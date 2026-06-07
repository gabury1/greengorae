from dataclasses import dataclass

from app.common.error.error_code import BaseErrorCode


@dataclass
class AppException(Exception):
    error_code: BaseErrorCode

    @property
    def status(self) -> int:
        return self.error_code.http_status

    @property
    def message(self) -> str:
        return self.error_code.message

    def __str__(self) -> str:
        return f"[{self.status}] {self.message}"
