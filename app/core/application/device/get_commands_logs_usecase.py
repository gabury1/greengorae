"""대시보드 '명령 로그' 조회 유스케이스."""
from app.common.error import AppException, DashboardErrorCode
from app.core.ports.repository import SensorRepository


class GetCommandsLogsUsecase:
    """대시보드 '명령 로그'를 커서 페이지네이션으로 조회하는 유스케이스."""

    def __init__(self, sensor_repository: SensorRepository):
        self.sensor_repository = sensor_repository

    def execute(self, store_id: str, limit: int, cursor: str | None):
        """매장의 명령 로그를 조회한다. 매장이 없으면 도메인 에러를 던진다."""
        logs = self.sensor_repository.list_dashboard_command_logs(store_id, limit, cursor)
        # None은 '빈 결과'가 아니라 '매장 자체가 없음' 신호 — 404성 도메인 에러로 번역.
        # (빈 로그 목록은 [] 로 내려오므로 여기서 걸리지 않음)
        if logs is None:
            raise AppException(DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND)
        return logs
