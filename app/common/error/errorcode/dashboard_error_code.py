"""common · Exception — 대시보드(greengorae-dashboard) 채널 전용 실패의 에러코드 카탈로그."""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class DashboardErrorCode(BaseErrorCode):
    DASHBOARD_UNAUTHORIZED = (HTTPStatus.UNAUTHORIZED, "Dashboard 인증이 필요합니다")
    DASHBOARD_FORBIDDEN = (HTTPStatus.FORBIDDEN, "Dashboard 접근 권한이 없습니다")
    DASHBOARD_AUTH_NOT_CONFIGURED = (HTTPStatus.INTERNAL_SERVER_ERROR, "Dashboard 인증 설정이 없습니다")
    # 400: 클라이언트가 되돌려준 페이지 토큰이 손상·위조·규격 불일치일 때. 두 조회
    # (명령 로그·센서 측정 로그)가 같은 코드를 쓴다 — 화면이 둘을 가려 다르게 다룰
    # 이유가 없고, 어느 쪽이든 답은 "첫 페이지부터 다시" 다.
    INVALID_DASHBOARD_LOG_CURSOR = (HTTPStatus.BAD_REQUEST, "유효하지 않은 로그 조회 커서입니다")
