from app.common.error import AppException, DashboardErrorCode
from app.core.ports.repository import SensorRepository


class GetCommandsLogsUsecase:
    def __init__(self, repo: SensorRepository):
        self.repo = repo

    def execute(self, store_id: str, limit: int, cursor: str | None):
        logs = self.repo.list_dashboard_command_logs(store_id, limit, cursor)
        if logs is None:
            raise AppException(DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND)
        return logs
