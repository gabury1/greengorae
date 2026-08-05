"""application · Usecase — 대시보드가 매장의 센서 측정 로그 최신 목록을 읽는다.

목적: 조회 뷰를 화면 모양으로 옮긴다.
핵심 책임: 조립 하나뿐이다 — 판정도 부작용도 없다.
주요 협력자: `TelemetryRepository`(조회 뷰).
"""

from app.core.application.device.result import SensorReadingLogResult
from app.core.ports.repositories.telemetry_repository import TelemetryRepository


class GetSensorReadingLogsUsecase:
    """매장의 센서 측정 로그 최신 `limit` 건을 준다.

    NOTE **커서 페이지네이션이 이름뿐이다.** `cursor` 를 받아 저장소까지 넘기지만 저장소가
    그것을 SQL 에 안 싣고 조용히 버린다 — 매 호출이 최신 `limit` 건만 돌려주므로 **두 번째
    페이지를 요청해도 첫 페이지가 온다.** 그래서 `next_cursor` 도 못 준다(라우터가 `None` 을
    하드코딩한다). 재료가 없어서가 아니다 — 마지막 항목의 정렬 키는 손에 있고,
    `GetRecentEventsUsecase` 가 `limit + 1` 로 읽어 `has_more` 를 판단하는 선례를 이미 세웠다
    (`common/pagination.CursorCodec`). 막힌 자리는 저장소이고, 그쪽 주석이 스스로
    "은수 판단 대기" 로 적어 뒀다(응답 계약이 움직이는 별건).
    """

    def __init__(self, sensor_repository: TelemetryRepository):
        self.sensor_repository = sensor_repository

    def execute(self, *, store_id: str, limit: int, cursor: str | None) -> list[SensorReadingLogResult]:
        """센서 측정 로그 최신 목록을 화면 모양으로 준다.

        Raises:
            AppException: 매장이 없으면 저장소가 도메인 에러를 던진다. 로그가 하나도
                없는 것은 오류가 아니라 빈 목록이다.
        """
        # 1. 조회 뷰를 읽는다.
        views = self.sensor_repository.list_dashboard_sensor_reading_logs(store_id, limit, cursor)
        # 2. 화면 모양으로 옮긴다.
        return [SensorReadingLogResult.of(view) for view in views]
