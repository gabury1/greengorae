import pytest

from app.core.ports.repositories.store_scope import UNSET
from app.common.error import AppException, StoreErrorCode
from app.core.application.device import GetSensorReadingLogsUsecase
from app.core.ports.contracts.dashboard import SensorReadingLogView


class FakeDashboardSensorReadingRepository:
    def __init__(self, logs):
        self.logs = logs
        self.calls = []

    def list_dashboard_sensor_reading_logs(
        self,
        store_id: str,
        limit: int = 100,
        cursor: str | None = None,
    ):
        self.calls.append((store_id, limit, cursor))
        # 진짜 저장소 계약을 반영한다 — 매장이 없으면 반환값이 아니라 도메인 에러로 알린다.
        # logs=None 은 이 스텁에서 "그 매장 없음"을 뜻한다.
        if self.logs is None:
            raise AppException(StoreErrorCode.STORE_NOT_FOUND)
        return self.logs


def test_get_sensor_reading_logs_returns_store_scoped_sensor_readings():
    logs = [
        SensorReadingLogView(
            id="018ff6f2-7b4a-7000-8d84-54c93f5b8a70",
            node_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a71",
            temperature_c=26.5,
            humidity_percent=55.0,
            measured_at="2026-06-07T10:30:00+00:00",
            extra={"rssi": -58},
        )
    ]
    repo = FakeDashboardSensorReadingRepository(logs)
    usecase = GetSensorReadingLogsUsecase(repo)

    result = usecase.execute(store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68", limit=100, cursor=None)

    # `limit + 1` 로 읽는다 — 그래야 다음 페이지가 있는지 안다(2026-08-05 커서 복구).
    # `UNSET` 은 "이 술어를 안 건다" 이고 `None`(SQL NULL)과 뜻이 다르다(store_scope).
    assert repo.calls == [("018ff6f2-7b4a-7000-8d84-54c93f5b8a68", 101, UNSET)]
    # 2026-08-05 부터 유즈케이스가 **조회 뷰를 화면 모양으로 옮긴다** — 저장소가 준 것을
    # 그대로 흘리지 않는다(Usecase §3: 라우터는 이 반환을 응답 본문으로 그대로 통과시킨다).
    assert [type(item).__name__ for item in result.items] == ["SensorReadingLogResult"]
    assert [item.model_dump() for item in result.items] == [view.model_dump() for view in logs]
    assert result.next_cursor is None, "한 건뿐이라 다음 페이지가 없다"


def test_get_sensor_reading_logs_propagates_store_not_found_from_repository():
    """매장 없음은 저장소가 도메인 에러로 확정하고, 유스케이스는 삼키지 않고 통과시킨다."""
    usecase = GetSensorReadingLogsUsecase(FakeDashboardSensorReadingRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68", limit=100, cursor=None)

    assert exc_info.value.error_code == StoreErrorCode.STORE_NOT_FOUND
