# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Common · 크로스커팅   [폴더: error]
# 왜 이 레이어인가: 도메인·애플리케이션·어댑터 어디서든 raise/catch할 수 있는
#   공용 예외 타입을 '정의'한다. 특정 유스케이스나 인프라에 묶이지 않고,
#   에러코드(BaseErrorCode)를 감싸 HTTP 상태·메시지를 파생시키는 순수 값 컨테이너다.
#   에러 처리는 전 레이어를 관통하는 관심사라 어느 안쪽/바깥쪽 레이어에도 속하지 않는다.
# 의존 규칙: 크로스커팅은 레이어 화살표 밖. 프레임워크·인프라(fastapi/sqlalchemy/mqtt)에
#   의존하지 않아야 어느 레이어에서든 안전하게 import 가능하다.
# 경계 점검: ✅ 표준 라이브러리(dataclasses)와 같은 common 내부 error_code만 import.
#   FastAPI/DB/외부 어댑터를 전혀 참조하지 않아 도메인에서도 부담 없이 던질 수 있다.
# ═══════════════════════════════════════════════════════
"""애플리케이션 공용 예외 타입.

- 목적: 에러코드를 예외로 감싸, raise 한 번으로 HTTP 상태·사용자 메시지가 함께
  실려 전 레이어를 타고 상위(주로 inbound 어댑터의 예외 핸들러)까지 전파되게 한다.
- 핵심 책임: error_code에서 status/message를 파생, detail로 상황별 컨텍스트 override.
- 주요 협력자: BaseErrorCode(코드→상태·기본메시지 계약). 실제 HTTP 변환은 이 파일이
  아니라 이 예외를 잡는 inbound 어댑터 쪽 핸들러의 몫이다.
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
