"""common · Exception — 실패를 에러코드와 함께 경계 밖으로 나르는 그릇."""

from dataclasses import dataclass

from app.common.error.error_code import BaseErrorCode


@dataclass
class AppException(Exception):
    error_code: BaseErrorCode
    detail: str | None = None  # 기본 메시지 대신 노출할 컨텍스트 메시지 (예: 충돌한 이름 포함)

    @property
    def status(self) -> int:
        """품은 에러코드가 정한 HTTP 상태."""
        return self.error_code.http_status

    @property
    def message(self) -> str:
        """사람에게 보일 문구. `detail` 이 있으면 그것을, 없으면 에러코드의 표준 메시지를 쓴다."""
        return self.detail or self.error_code.message

    def __str__(self) -> str:
        return f"[{self.status}] {self.message}"
