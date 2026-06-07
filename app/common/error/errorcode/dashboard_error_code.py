from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class DashboardErrorCode(BaseErrorCode):
    DASHBOARD_NOT_IMPLEMENTED = (HTTPStatus.NOT_IMPLEMENTED, "Dashboard API 구현이 아직 연결되지 않았습니다")
    DASHBOARD_STORE_NOT_FOUND = (HTTPStatus.NOT_FOUND, "Dashboard 매장을 찾을 수 없습니다")
    DASHBOARD_AIRCON_NOT_FOUND = (HTTPStatus.NOT_FOUND, "Dashboard 에어컨 제어 대상을 찾을 수 없습니다")
    DASHBOARD_INVALID_PERIOD = (HTTPStatus.BAD_REQUEST, "지원하지 않는 Dashboard 조회 기간입니다")
    DASHBOARD_INVALID_CONTROL_PAYLOAD = (HTTPStatus.BAD_REQUEST, "유효하지 않은 Dashboard 제어 payload입니다")
    DASHBOARD_UNAUTHORIZED = (HTTPStatus.UNAUTHORIZED, "Dashboard 인증이 필요합니다")
    DASHBOARD_FORBIDDEN = (HTTPStatus.FORBIDDEN, "Dashboard 접근 권한이 없습니다")
    DASHBOARD_AUTH_NOT_CONFIGURED = (HTTPStatus.INTERNAL_SERVER_ERROR, "Dashboard 인증 설정이 없습니다")
