"""대시보드 센서 측정 로그 조회 유스케이스."""

from app.core.application.device.helpers.dashboard import require_store
from app.core.ports.repositories.repository import SensorRepository


class GetSensorReadingLogsUsecase:
    """대시보드 센서 측정 로그를 커서 페이지네이션으로 조회하는 유스케이스."""

    def __init__(self, sensor_repository: SensorRepository):
        self.sensor_repository = sensor_repository

    def execute(self, store_id: str, limit: int, cursor: str | None):
        """매장의 센서 측정 로그를 조회한다. 매장이 없으면 도메인 에러를 던진다."""
        logs = self.sensor_repository.list_dashboard_sensor_reading_logs(
            store_id,
            limit,
            cursor,
        )
        # None(매장 없음)은 require_store가 404성 도메인 에러로 번역, 빈 목록([])은 통과.
        return require_store(logs)
