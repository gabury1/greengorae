from dataclasses import dataclass

from app.common.error.error_code import BaseErrorCode


@dataclass
class AppException(Exception):
    error_code: BaseErrorCode
    detail: str | None = None  # 기본 메시지 대신 노출할 컨텍스트 메시지 (예: 충돌한 이름 포함)

    @property
    def status(self) -> int:
        return self.error_code.http_status

    @property
    def message(self) -> str:
        return self.detail or self.error_code.message

    def __str__(self) -> str:
        return f"[{self.status}] {self.message}"
