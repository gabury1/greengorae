"""애플리케이션 공용 예외 타입.

- 목적: 에러코드를 예외로 감싸, raise 한 번으로 HTTP 상태·사용자 메시지가 함께
  실려 전 레이어를 타고 상위(주로 inbound 어댑터의 예외 핸들러)까지 전파되게 한다.
- 핵심 책임: error_code에서 status/message를 파생, detail로 상황별 컨텍스트 override.
- 주요 협력자: BaseErrorCode(코드→상태·기본메시지 계약). 실제 HTTP 변환은 이 파일이
  아니라 이 예외를 잡는 inbound 어댑터 쪽 핸들러의 몫이다.
- 제약: 프레임워크·인프라(fastapi/sqlalchemy/mqtt) 무의존을 유지해야 도메인에서도
  부담 없이 raise 할 수 있다.
"""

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
        # detail이 있으면 상황별 메시지 우선, 없으면 에러코드의 표준 메시지로 폴백
        return self.detail or self.error_code.message

    def __str__(self) -> str:
        return f"[{self.status}] {self.message}"
