from datetime import datetime, timedelta, timezone

import pytest

from app.common.error import AppException, MobileErrorCode
from app.core.application.auth import CurrentSession
from app.core.application.mobile import GetMobileHomeUsecase
from app.core.domain.models import MobileHomeSnapshot


NOW = datetime(2026, 6, 7, 12, 0, tzinfo=timezone.utc)


class FakeMobileHomeRepository:
    def __init__(self, snapshot: MobileHomeSnapshot | None):
        self.snapshot = snapshot
        self.calls = []

    def get_mobile_home_snapshot(self, store_id: str) -> MobileHomeSnapshot | None:
        self.calls.append(store_id)
        return self.snapshot


def current_session() -> CurrentSession:
    return CurrentSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )


def snapshot(**overrides) -> MobileHomeSnapshot:
    data = {
        "store_id": "018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        "store_name": "A PC방",
        "store_status": "ACTIVE",
        "active_policy_exists": True,
        "policy_min_c": 24.0,
        "policy_max_c": 27.0,
        "latest_temperature_c": 25.1,
        "latest_humidity_percent": 48.0,
        "latest_sensor_seen_at": NOW - timedelta(minutes=3),
        "pause_reflected_at": None,
        "last_applied_at": NOW - timedelta(minutes=20),
        "ac_count": 2,
        "rated_power_kw": None,
        "avoided_runtime_min": None,
    }
    data.update(overrides)
    return MobileHomeSnapshot(**data)


def make_usecase(home_snapshot: MobileHomeSnapshot | None) -> GetMobileHomeUsecase:
    return GetMobileHomeUsecase(FakeMobileHomeRepository(home_snapshot), clock=lambda: NOW)


def test_mobile_home_returns_running_fresh_comfortable_state():
    usecase = make_usecase(snapshot())

    result = usecase.execute(current_session())

    assert result["store"] == {"id": current_session().store_id, "name": "A PC방"}
    assert result["automation"] == {
        "status": "running",
        "label": "자동제어 중",
        "pause_reflected_at": None,
    }
    assert result["sensor_status"] == {
        "temperature_c": 25.1,
        "humidity_percent": 48.0,
        "last_sensor_seen_at": "2026-06-07T11:57:00+00:00",
    }
    assert result["comfort"] == {
        "status": "comfortable",
        "message": "쾌적함을 유지하며 운영 중입니다",
    }
    assert result["control"] == {"last_applied_at": "2026-06-07T11:40:00+00:00"}
    assert result["freshness"]["status"] == "fresh"
    assert result["quick_alert"] is None


def test_mobile_home_returns_no_data_when_sensor_reading_is_missing():
    usecase = make_usecase(
        snapshot(
            latest_temperature_c=None,
            latest_humidity_percent=None,
            latest_sensor_seen_at=None,
        )
    )

    result = usecase.execute(current_session())

    assert result["sensor_status"] == {
        "temperature_c": None,
        "humidity_percent": None,
        "last_sensor_seen_at": None,
    }
    assert result["freshness"]["status"] == "no_data"
    assert result["comfort"]["status"] == "unknown"
    assert result["quick_alert"]["title"] == "센서 데이터가 없습니다"


def test_mobile_home_returns_stale_freshness_and_alert_when_sensor_is_old():
    usecase = make_usecase(snapshot(latest_sensor_seen_at=NOW - timedelta(minutes=18)))

    result = usecase.execute(current_session())

    assert result["freshness"]["status"] == "stale"
    assert result["quick_alert"] == {
        "level": "warning",
        "title": "센서 수신이 지연되고 있습니다",
        "message": "마지막 센서 수신이 18분 전입니다.",
    }


@pytest.mark.parametrize(
    ("temperature", "expected_status", "expected_title"),
    [
        (28.0, "warm", "매장이 설정 범위보다 덥습니다"),
        (23.0, "cold", "매장이 설정 범위보다 춥습니다"),
    ],
)
def test_mobile_home_calculates_comfort_from_policy_range(temperature, expected_status, expected_title):
    usecase = make_usecase(snapshot(latest_temperature_c=temperature))

    result = usecase.execute(current_session())

    assert result["comfort"]["status"] == expected_status
    assert result["quick_alert"]["title"] == expected_title


def test_mobile_home_marks_inactive_and_unknown_comfort_without_active_policy():
    usecase = make_usecase(snapshot(active_policy_exists=False, policy_min_c=None, policy_max_c=None))

    result = usecase.execute(current_session())

    assert result["automation"]["status"] == "inactive"
    assert result["comfort"]["status"] == "unknown"


def test_mobile_home_marks_pause_feedback_as_paused_and_prioritizes_no_data_alert():
    usecase = make_usecase(
        snapshot(
            pause_reflected_at=NOW - timedelta(minutes=1),
            latest_temperature_c=None,
            latest_humidity_percent=None,
            latest_sensor_seen_at=None,
        )
    )

    result = usecase.execute(current_session())

    assert result["automation"] == {
        "status": "paused",
        "label": "자동제어 중지 요청 반영",
        "pause_reflected_at": "2026-06-07T11:59:00+00:00",
    }
    assert result["quick_alert"]["title"] == "센서 데이터가 없습니다"


def test_mobile_home_returns_insufficient_savings_estimate_without_metered_basis():
    usecase = make_usecase(snapshot())

    result = usecase.execute(current_session())

    assert result["savings_estimate"] == {
        "period": "today",
        "estimated_kwh": None,
        "avoided_runtime_min": None,
        "rated_power_kw": None,
        "ac_count": 2,
        "confidence": "insufficient_data",
        "method": "insufficient_data",
        "basis": "전력량계 실측 데이터가 없어 추정하지 않았습니다",
        "is_metered": False,
    }
    assert "raw_sensor_logs" not in result
    assert "raw_command_payload" not in result


def test_mobile_home_raises_when_store_snapshot_does_not_exist():
    usecase = make_usecase(None)

    with pytest.raises(AppException) as exc_info:
        usecase.execute(current_session())

    assert exc_info.value.error_code == MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND
