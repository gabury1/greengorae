from datetime import datetime, timedelta, timezone

import pytest

from app.common.error import AppException, DashboardErrorCode, MobileErrorCode
from app.core.application.auth import CurrentSession
from app.core.application.store import GetStoreStatusSnapshotUsecase
from app.core.domain.models import DashboardSavingsEstimateInputs
from app.core.domain.services import SavingsEstimateService
from app.core.ports.read_models.store import (
    StoreStatusSnapshotView,
    StoreZoneSnapshotView,
)


NOW = datetime(2026, 6, 7, 12, 0, tzinfo=timezone.utc)


class FakeMobileHomeRepository:
    def __init__(
        self,
        snapshot: StoreStatusSnapshotView | None,
        zones: list[StoreZoneSnapshotView] | None = None,
        savings_inputs: DashboardSavingsEstimateInputs | None = None,
        savings_error: AppException | None = None,
    ):
        self.snapshot = snapshot
        self.zones = zones or []
        self.savings_inputs = savings_inputs
        self.savings_error = savings_error
        self.calls = []
        self.zone_calls = []
        self.savings_calls = []

    def get_store_status_snapshot(self, store_id: str) -> StoreStatusSnapshotView | None:
        self.calls.append(store_id)
        return self.snapshot

    def list_store_zone_snapshots(self, store_id: str) -> list[StoreZoneSnapshotView]:
        self.zone_calls.append(store_id)
        return self.zones

    def get_dashboard_savings_estimate_inputs(self, store_id: str, period: str):
        self.savings_calls.append((store_id, period))
        # 진짜 저장소 계약을 반영한다 — 매장이 없으면 반환값이 아니라 도메인 에러로 알린다
        # (`postgres_insights_repository.get_dashboard_savings_estimate_inputs`). savings_error 를 준
        # 테스트만 이 경로를 탄다.
        if self.savings_error is not None:
            raise self.savings_error
        if self.savings_inputs is not None:
            return self.savings_inputs
        return DashboardSavingsEstimateInputs(
            active_ac_count=self.snapshot.ac_count if self.snapshot else 0,
            candidates=[],
        )


def current_session() -> CurrentSession:
    return CurrentSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )


def snapshot(**overrides) -> StoreStatusSnapshotView:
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
    return StoreStatusSnapshotView(**data)


def make_usecase(
    home_snapshot: StoreStatusSnapshotView | None,
    zones: list[StoreZoneSnapshotView] | None = None,
    savings_inputs: DashboardSavingsEstimateInputs | None = None,
    savings_error: AppException | None = None,
) -> GetStoreStatusSnapshotUsecase:
    # 같은 가짜가 store 포트(스냅샷·존)와 절감 입력 조회를 함께 만족한다.
    repository = FakeMobileHomeRepository(home_snapshot, zones, savings_inputs, savings_error)
    return GetStoreStatusSnapshotUsecase(
        repository,
        repository,
        SavingsEstimateService(),
        clock=lambda: NOW,
    )


def test_mobile_home_returns_running_fresh_comfortable_state():
    # 헤드라인 온도/습도는 zone(에어컨-페어링)에서 온다(TG-193 #1) — snapshot 값과 맞춘 zone 제공.
    usecase = make_usecase(snapshot(), [zone(latest_temperature_c=25.1, latest_humidity_percent=48.0)])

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
def test_mobile_home_calculates_comfort_from_policy_range(
    temperature,
    expected_status,
    expected_title,
):
    # 헤드라인 comfort는 대표 온도(=최신 zone)로 판정한다(TG-193 #1).
    usecase = make_usecase(snapshot(), [zone(latest_temperature_c=temperature)])

    result = usecase.execute(current_session())

    assert result["comfort"]["status"] == expected_status
    assert result["quick_alert"]["title"] == expected_title


def test_mobile_home_headline_uses_freshest_zone_and_ignores_hub_reading():
    """TG-193 #1: 헤드라인 온도/습도 = 여러 zone 중 가장 최근 수신된 zone 값. hub 스냅샷 값은 헤드라인에 안 쓴다."""
    zones = [
        zone(latest_temperature_c=22.0, latest_sensor_seen_at=NOW - timedelta(minutes=10)),
        zone(
            aircon_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a71",
            aircon_name="2층 창가",
            latest_temperature_c=26.0,
            latest_humidity_percent=52.0,
            latest_sensor_seen_at=NOW - timedelta(minutes=1),
        ),
    ]
    usecase = make_usecase(snapshot(latest_temperature_c=99.0, latest_humidity_percent=10.0), zones)

    result = usecase.execute(current_session())

    assert result["sensor_status"]["temperature_c"] == 26.0
    assert result["sensor_status"]["humidity_percent"] == 52.0


def test_mobile_home_headline_null_when_zones_have_no_reading_despite_hub_value():
    """TG-193 #1: zone 리딩이 없고 hub(미페어)만 값이 있으면 헤드라인은 폴백 없이 null.
    단 freshness/last_seen 은 hub-path라 '센서 살아있음'은 유지된다."""
    usecase = make_usecase(
        snapshot(latest_temperature_c=30.0, latest_humidity_percent=55.0),
        [
            zone(
                latest_temperature_c=None,
                latest_humidity_percent=None,
                latest_sensor_seen_at=None,
            )
        ],
    )

    result = usecase.execute(current_session())

    assert result["sensor_status"]["temperature_c"] is None
    assert result["sensor_status"]["humidity_percent"] is None
    assert result["comfort"]["status"] == "unknown"
    assert result["freshness"]["status"] == "fresh"


def test_mobile_home_marks_inactive_and_unknown_comfort_without_active_policy():
    usecase = make_usecase(
        snapshot(
            active_policy_exists=False,
            policy_min_c=None,
            policy_max_c=None,
        )
    )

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


def test_mobile_home_calculates_precise_sum_savings_estimate_via_shared_service():
    """D1: get_mobile_home도 SavingsEstimateService의 후보별 정밀합산을 쓴다 —
    균일 rated_power_kw 합 × ac_count의 단순곱(구 버그)이 아니다."""
    from app.core.domain.models import DashboardSavingsCandidate

    savings_inputs = DashboardSavingsEstimateInputs(
        active_ac_count=3,
        candidates=[
            DashboardSavingsCandidate(
                aircon_id="aircon-1",
                decided_action="COOL_OFF",
                avoided_runtime_min=30,
                rated_kw=2.4,
            ),
            DashboardSavingsCandidate(
                aircon_id="aircon-2",
                decided_action="FAN_ONLY",
                avoided_runtime_min=15,
                rated_kw=1.2,
            ),
        ],
    )
    usecase = make_usecase(snapshot(ac_count=3), savings_inputs=savings_inputs)

    result = usecase.execute(current_session())

    assert result["savings_estimate"] == {
        "period": "today",
        "estimated_kwh": pytest.approx(1.5),
        "avoided_runtime_min": 45,
        "rated_power_kw": pytest.approx(3.6),
        "ac_count": 3,
        "confidence": "low",
        "method": "control_log_based",
        "basis": "자동제어 전 같은 시간대 기준 대비",
        "is_metered": False,
    }


def test_mobile_home_propagates_savings_inputs_domain_error():
    """저장소가 절감 입력 조회에서 도메인 에러를 던지면 홈 조립이 그걸 그대로 올린다 —
    삼키고 빈 절감치로 응답하지 않는다."""
    usecase = make_usecase(
        snapshot(),
        savings_error=AppException(DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND),
    )

    with pytest.raises(AppException) as exc_info:
        usecase.execute(current_session())

    assert exc_info.value.error_code == DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND
    # raise 경로를 실제로 밟았는지 — 저장소가 호출됐다는 기록으로 확인한다.
    assert usecase.insights_repository.savings_calls == [(current_session().store_id, "today")]


def zone(**overrides) -> StoreZoneSnapshotView:
    data = {
        "aircon_id": "018ff6f2-7b4a-7000-8d84-54c93f5b8a70",
        "aircon_name": "1층 홀",
        "latest_temperature_c": 25.5,
        "latest_humidity_percent": 47.0,
        "latest_sensor_seen_at": NOW - timedelta(minutes=2),
    }
    data.update(overrides)
    return StoreZoneSnapshotView(**data)


def test_mobile_home_maps_zones_with_per_zone_comfort():
    """TG-193: 에어컨(zone)별 최신 온도 배열 — 온도 있는 zone은 매장 정책으로 comfort 계산,
    센서 리딩 없는 zone은 comfort 'unknown'."""
    zones = [
        zone(),
        zone(
            aircon_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a71",
            aircon_name="2층 창가",
            latest_temperature_c=None,
            latest_humidity_percent=None,
            latest_sensor_seen_at=None,
        ),
    ]
    usecase = make_usecase(snapshot(), zones)

    result = usecase.execute(current_session())

    assert result["zones"] == [
        {
            "id": "018ff6f2-7b4a-7000-8d84-54c93f5b8a70",
            "name": "1층 홀",
            "temperature_c": 25.5,
            "humidity_percent": 47.0,
            "co2_ppm": None,
            "comfort_status": "comfortable",
            "automation_status": "running",
            "last_sensor_seen_at": "2026-06-07T11:58:00+00:00",
        },
        {
            "id": "018ff6f2-7b4a-7000-8d84-54c93f5b8a71",
            "name": "2층 창가",
            "temperature_c": None,
            "humidity_percent": None,
            "co2_ppm": None,
            "comfort_status": "unknown",
            "automation_status": "running",
            "last_sensor_seen_at": None,
        },
    ]


@pytest.mark.parametrize(
    ("temperature", "expected_status"),
    [
        (28.0, "warm"),
        (23.0, "cold"),
        (24.0, "comfortable"),
    ],
)
def test_mobile_home_zone_comfort_uses_store_policy_range(temperature, expected_status):
    """zone comfort는 매장 대표 정책(target range) 기준으로 zone 온도를 판정한다."""
    usecase = make_usecase(snapshot(), [zone(latest_temperature_c=temperature)])

    result = usecase.execute(current_session())

    assert result["zones"][0]["comfort_status"] == expected_status


def test_mobile_home_zone_comfort_unknown_without_policy_range():
    """정책 범위가 없으면 온도가 있어도 zone comfort 'unknown'."""
    usecase = make_usecase(
        snapshot(active_policy_exists=False, policy_min_c=None, policy_max_c=None),
        [zone()],
    )

    result = usecase.execute(current_session())

    assert result["zones"][0]["comfort_status"] == "unknown"
    assert result["zones"][0]["automation_status"] == "inactive"


def test_mobile_home_zones_share_store_automation_status_when_paused():
    """v1 결정: zone automation_status는 매장 대표 값 공유."""
    usecase = make_usecase(snapshot(pause_reflected_at=NOW - timedelta(minutes=1)), [zone()])

    result = usecase.execute(current_session())

    assert result["zones"][0]["automation_status"] == "paused"


@pytest.mark.parametrize(
    ("age", "expected_temperature", "expected_comfort"),
    [
        (timedelta(minutes=9), 25.5, "comfortable"),
        (timedelta(minutes=10), None, "unknown"),
        (timedelta(minutes=25), None, "unknown"),
    ],
)
def test_mobile_home_zone_hides_stale_reading(
    age,
    expected_temperature,
    expected_comfort,
):
    """마지막 수신이 10분 이상 지난 zone은 끊긴 것으로 보고 온도/습도를 null로 보낸다.
    과거 리딩이 현재 온도처럼 위장되지 않게 한다. last_sensor_seen_at은 그대로 노출."""
    seen_at = NOW - age
    usecase = make_usecase(snapshot(), [zone(latest_sensor_seen_at=seen_at)])

    result = usecase.execute(current_session())

    zone_payload = result["zones"][0]
    assert zone_payload["temperature_c"] == expected_temperature
    assert zone_payload["humidity_percent"] == (47.0 if expected_temperature else None)
    assert zone_payload["comfort_status"] == expected_comfort
    assert zone_payload["last_sensor_seen_at"] == seen_at.isoformat()


def test_mobile_home_headline_ignores_stale_zone_readings():
    """헤드라인(sensor_status)도 같은 10분 컷 — 전 zone이 stale이면 null, comfort unknown."""
    usecase = make_usecase(
        snapshot(),
        [zone(latest_sensor_seen_at=NOW - timedelta(minutes=30))],
    )

    result = usecase.execute(current_session())

    assert result["sensor_status"]["temperature_c"] is None
    assert result["sensor_status"]["humidity_percent"] is None
    assert result["comfort"]["status"] == "unknown"


def test_mobile_home_headline_uses_freshest_non_stale_zone():
    """stale zone과 fresh zone이 섞이면 헤드라인은 fresh zone에서만 뽑는다."""
    stale = zone(
        aircon_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a71",
        aircon_name="끊긴 에어컨",
        latest_temperature_c=21.3,
        latest_humidity_percent=40.0,
        latest_sensor_seen_at=NOW - timedelta(minutes=40),
    )
    fresh = zone(latest_temperature_c=25.5, latest_sensor_seen_at=NOW - timedelta(minutes=2))
    usecase = make_usecase(snapshot(), [stale, fresh])

    result = usecase.execute(current_session())

    assert result["sensor_status"]["temperature_c"] == 25.5
    assert result["sensor_status"]["humidity_percent"] == 47.0


def test_mobile_home_returns_empty_zones_for_store_without_aircons():
    """에어컨 0개(ONBOARDING) 매장 — zones는 빈 배열, 에러 없이."""
    usecase = make_usecase(snapshot(ac_count=0), [])

    result = usecase.execute(current_session())

    assert result["zones"] == []


def test_mobile_home_raises_when_store_snapshot_does_not_exist():
    usecase = make_usecase(None)

    with pytest.raises(AppException) as exc_info:
        usecase.execute(current_session())

    assert exc_info.value.error_code == MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND
