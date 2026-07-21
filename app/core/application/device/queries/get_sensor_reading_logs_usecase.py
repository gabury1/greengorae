"""대시보드 센서 측정 로그 조회 유스케이스."""

from app.common.error import AppException, DashboardErrorCode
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
        # 저장소가 '매장 자체가 없음'은 None으로, '로그가 없음'은 빈 목록으로 구분해 돌려준다.
        # None만 404성 도메인 에러로 승격하고 []는 정상 통과시킨다.
        if logs is None:
            raise AppException(DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND)
        return logs
