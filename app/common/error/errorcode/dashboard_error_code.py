from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class DashboardErrorCode(BaseErrorCode):
    DASHBOARD_NOT_IMPLEMENTED = (HTTPStatus.NOT_IMPLEMENTED, "Dashboard API 구현이 아직 연결되지 않았습니다")
