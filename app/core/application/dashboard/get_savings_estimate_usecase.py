from app.common.error import AppException, DashboardErrorCode


class GetSavingsEstimateUsecase:
    def execute(self, store_id: str, period: str):
        raise AppException(DashboardErrorCode.DASHBOARD_NOT_IMPLEMENTED)
