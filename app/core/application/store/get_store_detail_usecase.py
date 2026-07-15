from app.common.error import AppException, DashboardErrorCode
from app.core.ports.repository import SensorRepository


class GetStoreDetailUsecase:
    def __init__(self, repo: SensorRepository):
        self.repo = repo

    def execute(self, store_id: str):
        detail = self.repo.get_dashboard_store_detail(store_id)
        if detail is None:
            raise AppException(DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND)
        return detail
