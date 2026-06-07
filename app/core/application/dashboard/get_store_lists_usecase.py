from app.common.error import AppException, DashboardErrorCode


class GetStoreListsUsecase:
    def execute(self):
        raise AppException(DashboardErrorCode.DASHBOARD_NOT_IMPLEMENTED)
