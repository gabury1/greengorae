from app.common.error import AppException, DashboardErrorCode


class GetStoreDetailUsecase:
    def execute(self, store_id: str):
        raise AppException(DashboardErrorCode.DASHBOARD_NOT_IMPLEMENTED)
