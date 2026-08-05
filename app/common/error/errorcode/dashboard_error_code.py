"""대시보드(greengorae-dashboard) 채널 전용 실패의 에러코드 카탈로그.

핵심 책임:
- 각 실패 상황을 (HTTPStatus, 한글 메시지) 쌍으로 한 곳에 열거해, 유스케이스나
  인바운드 어댑터가 예외를 던질 때 참조할 단일 출처(single source of truth)를 제공.
- BaseErrorCode를 상속해 공통 에러 표현/직렬화 규약을 그대로 따른다.

주요 협력자:
- app.common.error.error_code.BaseErrorCode — 에러코드 기반 클래스(값 구조·동작 계약).
- http.HTTPStatus — 각 에러의 표준 HTTP 상태 매핑.

여기 남은 코드의 기준: 전송·인증·프로토콜. `DASHBOARD_NOT_IMPLEMENTED`·
`DASHBOARD_UNAUTHORIZED`·`DASHBOARD_FORBIDDEN`·`DASHBOARD_AUTH_NOT_CONFIGURED`는 이
채널의 전송/인증 계층 문제라 다른 채널(mobile·device)이 같은 업무를 해도 같은 실패를
낼 일이 없다.

⚠️ `WORK_ORDER_*`는 여기 있었다가 `OpsErrorCode`(`ops_error_code.py`)로 옮겼다
(2026-07-30) — `WorkOrder` 엔티티가 생기면서 소비자가 dashboard usecase 하나가 아니게
됐고, `test_channel_catalog_isolation`이 domain 이 이 채널 카탈로그를 import하는 것을
막는다. 이름은 그대로다(API 계약 무변경).

멤버 이름은 응답 `code` 값 그 자체다(error_handler.py가 enum 멤버 이름을 그대로 싣는다) —
이름을 바꾸면 그 순간 API 계약이 깨진다. 소유(어느 클래스에 두는가)를 옮기는 것과 이름을
바꾸는 것은 다르다.
"""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class DashboardErrorCode(BaseErrorCode):
    DASHBOARD_NOT_IMPLEMENTED = (HTTPStatus.NOT_IMPLEMENTED, "Dashboard API 구현이 아직 연결되지 않았습니다")
    DASHBOARD_UNAUTHORIZED = (HTTPStatus.UNAUTHORIZED, "Dashboard 인증이 필요합니다")
    DASHBOARD_FORBIDDEN = (HTTPStatus.FORBIDDEN, "Dashboard 접근 권한이 없습니다")
    DASHBOARD_AUTH_NOT_CONFIGURED = (HTTPStatus.INTERNAL_SERVER_ERROR, "Dashboard 인증 설정이 없습니다")
    # 400: 클라이언트가 되돌려준 페이지 토큰이 손상·위조·규격 불일치일 때. 두 조회
    # (명령 로그·센서 측정 로그)가 같은 코드를 쓴다 — 화면이 둘을 가려 다르게 다룰
    # 이유가 없고, 어느 쪽이든 답은 "첫 페이지부터 다시" 다.
    INVALID_DASHBOARD_LOG_CURSOR = (HTTPStatus.BAD_REQUEST, "유효하지 않은 로그 조회 커서입니다")
