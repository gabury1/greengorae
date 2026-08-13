"""application · Usecase — 대시보드가 매장의 센서 측정 로그 한 페이지를 읽는다.

커서 토큰을 정렬 키로 풀어 저장소에 넘기고, 돌아온 조회 뷰를 화면 모양으로 옮겨 다음
페이지 지점을 실어 준다.

- 커서를 정렬 키로 풀어 저장소에 넘기고, 결과를 Result 로 조립한다. 판정도 부작용도 없다.
- 규칙을 맡길 도메인 서비스가 없다. 토큰 규격은 `CursorCodec`, 조회는
  `TelemetryRepository` 가 진다.
- 트랜잭션을 열지 않는다. 조회뿐이다.
"""

from app.common.error import DashboardErrorCode
from app.common.pagination import CursorCodec
from app.core.ports.repositories.store_scope import UNSET
from app.core.application.device.result.sensor_reading_log_result import (
    SensorReadingLogResult,
    SensorReadingLogsPageResult,
)
from app.core.ports.repositories.telemetry_repository import TelemetryRepository

# 순서가 계약이다 — SQL 의 `ORDER BY measured_at DESC, id DESC` 와 같은 순서로 적는다.
SENSOR_READING_LOGS_CURSOR = CursorCodec(
    fields=("measured_at", "id"),
    temporal=("measured_at",),
    invalid=DashboardErrorCode.INVALID_DASHBOARD_LOG_CURSOR,
)


class GetSensorReadingLogsUsecase:
    """매장의 센서 측정 로그를 커서 페이지네이션으로 조회한다."""

    def __init__(self, sensor_repository: TelemetryRepository):
        self.sensor_repository = sensor_repository

    def execute(self, *, store_id: str, limit: int, cursor: str | None) -> SensorReadingLogsPageResult:
        """센서 측정 로그 한 페이지와 다음 지점을 준다.

        1. 커서 토큰을 정렬 키로 푼다 — 저장소는 토큰 형식을 모른다.
        2. 저장소에서 `limit + 1` 건을 읽는다. 그 한 건이 "다음이 있다" 의 근거다.
        3. 조회 뷰를 화면 모양으로 옮기고, 더 볼 것이 있을 때만 다음 지점을 싣는다.

        Args:
            store_id: 매장. 경계는 저장소가 조인으로 건다.
            limit: 한 페이지에 실을 최대 건수.
            cursor: 직전 페이지가 준 `next_cursor`. 첫 페이지면 `None`.

        Returns:
            이 페이지의 항목과 다음 커서. 더 볼 것이 없으면 `next_cursor` 가 `None` 이다.

        Raises:
            AppException: 커서가 어긋나면 `INVALID_DASHBOARD_LOG_CURSOR`,
                매장이 없으면 저장소가 도메인 에러를 던진다.
        """
        # 1 토큰을 정렬 키로 푼다 — 저장소는 토큰 형식을 모른다.
        # 커서가 없으면 술어를 안 건다 — `None` 은 SQL NULL 이라 뜻이 다르다(store_scope).
        after = SENSOR_READING_LOGS_CURSOR.decode_key(cursor) if cursor else UNSET

        # 2 **한 개 더** 읽는다. 그래야 다음 페이지가 있는지 알 수 있다.
        rows = self.sensor_repository.find_sensor_readings(store_id, limit + 1, after)
        has_more = len(rows) > limit
        page = rows[:limit]

        # 3 화면 모양으로 옮기고, 더 볼 것이 있을 때만 지점을 싣는다.
        return SensorReadingLogsPageResult(
            items=[SensorReadingLogResult.of(view) for view in page],
            next_cursor=(
                SENSOR_READING_LOGS_CURSOR.encode(measured_at=page[-1].measured_at, id=page[-1].id)
                if has_more and page
                else None
            ),
        )
