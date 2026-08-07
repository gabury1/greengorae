"""common · Exception — 실패를 에러코드와 함께 경계 밖으로 나르는 그릇.

`raise` 한 번으로 HTTP 상태와 사용자 메시지가 함께 실려 전 레이어를 타고 인바운드 어댑터의
예외 핸들러까지 올라간다. 상태·기본 메시지는 품은 에러코드에서 파생하고, 이 그릇이 더하는
것은 상황별 컨텍스트(`detail`) 하나뿐이다 — HTTP 응답으로의 실제 번역은 여기가 아니라 이
예외를 잡는 경계(`error_handler.py`)의 몫이다.

- 품은 에러코드가 상태·메시지 계약이다. 클라이언트는 코드 이름으로 기계적 분기를 한다.
- 프레임워크·인프라(fastapi·sqlalchemy·mqtt) 무의존을 지킨다 — 그래야 도메인도 부담 없이
  던지고, 실패가 도메인 순수성을 깨지 않은 채 경계를 건넌다.
- `detail` 은 사람 몫이라 상황마다 바꿔도 되지만, 코드는 기계 몫이라 고정이다.
"""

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
