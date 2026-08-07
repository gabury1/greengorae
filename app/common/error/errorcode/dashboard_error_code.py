"""common · Exception — 대시보드(greengorae-dashboard) 채널 전용 실패의 에러코드 카탈로그.

이 채널의 **전송·인증·프로토콜** 계층에서만 나는 실패를 (HTTPStatus, 한글 메시지) 쌍으로
모은다. 업무 실패는 여기 없다 — 다른 채널(mobile·device)이 같은 업무를 하면 같은 실패가
나므로 그것들은 도메인 카탈로그가 든다. HTTP 로의 실제 번역은 인바운드 어댑터의 예외
핸들러 몫이다.

- **채널 이름이 붙은 어휘다.** 도메인·저장소가 이 카탈로그를 던지면 안쪽이 바깥 채널을 아는
  셈이 된다. `test_channel_catalog_isolation` 이 domain 의 import 를 막는다.
- NOTE **멤버 이름이 곧 응답 `code` 값이다** — `error_handler.py` 가 enum 멤버 이름을 그대로
  싣는다. 개명은 그 순간 API 계약 변경이고, 소유를 옮기는 것과는 다른 일이다.
- 작업서 실패는 여기가 아니라 `ops_error_code.OpsErrorCode` 가 든다. `WorkOrder` 엔티티가
  직접 던지므로 소비자가 대시보드 하나가 아니다.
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
