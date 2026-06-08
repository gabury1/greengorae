import pytest

from app.common.error import AppException, DashboardErrorCode
from app.core.application.dashboard import GetSensorReadingLogsUsecase
from app.core.domain.models import DashboardSensorReadingLog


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
        return self.logs


def test_get_sensor_reading_logs_returns_store_scoped_sensor_readings():
    logs = [
        DashboardSensorReadingLog(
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

    result = usecase.execute("018ff6f2-7b4a-7000-8d84-54c93f5b8a68", 100, None)

    assert repo.calls == [("018ff6f2-7b4a-7000-8d84-54c93f5b8a68", 100, None)]
    assert result == logs


def test_get_sensor_reading_logs_raises_when_store_does_not_exist():
    usecase = GetSensorReadingLogsUsecase(FakeDashboardSensorReadingRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute("018ff6f2-7b4a-7000-8d84-54c93f5b8a68", 100, None)

    assert exc_info.value.error_code == DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND
