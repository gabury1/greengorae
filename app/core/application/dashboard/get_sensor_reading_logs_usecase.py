from app.common.error import AppException, DashboardErrorCode


class GetSensorReadingLogsUsecase:
    def execute(self, store_id: str, limit: int, cursor: str | None):
        raise AppException(DashboardErrorCode.DASHBOARD_NOT_IMPLEMENTED)
