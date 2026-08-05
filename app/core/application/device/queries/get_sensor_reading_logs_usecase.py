"""application · Usecase — 대시보드가 매장의 센서 측정 로그 한 페이지를 읽는다.

목적: 조회 뷰를 화면 모양으로 옮긴다.
핵심 책임: 조립 하나뿐이다 — 판정도 부작용도 없다.
주요 협력자: `TelemetryRepository`(조회 뷰).
"""

from app.core.application.device.result import SensorReadingLogResult
from app.core.ports.repositories.telemetry_repository import TelemetryRepository


class GetSensorReadingLogsUsecase:
    """매장의 센서 측정 로그를 커서 페이지네이션으로 조회한다.

    NOTE `next_cursor` 를 못 준다 — `GetCommandsLogsUsecase` 와 같은 이유다(저장소가
    `list` 만 돌려준다). 지금은 라우터가 `None` 을 하드코딩한다.
    """

    def __init__(self, sensor_repository: TelemetryRepository):
        self.sensor_repository = sensor_repository

    def execute(self, *, store_id: str, limit: int, cursor: str | None) -> list[SensorReadingLogResult]:
        """센서 측정 로그 한 페이지를 화면 모양으로 준다.

        Raises:
            AppException: 매장이 없으면 저장소가 도메인 에러를 던진다. 로그가 하나도
                없는 것은 오류가 아니라 빈 목록이다.
        """
        # 1. 조회 뷰를 읽는다.
        views = self.sensor_repository.list_dashboard_sensor_reading_logs(store_id, limit, cursor)
        # 2. 화면 모양으로 옮긴다.
        return [SensorReadingLogResult.of(view) for view in views]
