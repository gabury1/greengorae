from app.common.error import AppException, DashboardErrorCode


class ManualControlUsecase:
    def execute(self, store_id: str, request):
        raise AppException(DashboardErrorCode.DASHBOARD_NOT_IMPLEMENTED)
