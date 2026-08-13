from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

import pytest

from app.common.error import AppException, MobileErrorCode
from app.core.application.auth import MobileSession
from app.core.application.store import UpdateStoreTemperatureRangeUsecase


@dataclass
class FakeTemperatureRange:
    min_c: float
    max_c: float


class FakeControlPolicyRepository:
    """원자 `ControlPolicyRepository.retune` 만 채운 fake.

    온도범위는 `stores` 가 아니라 `control_policies`(매장 대표 정책)에 산다 — 전에는 그
    UPDATE 가 `StoreRepository` 에 얹혀 있었다.
    """

    def __init__(self, updated_range):
        self.updated_range = updated_range
        self.calls = []

    def retune(
        self,
        *,
        store_id: UUID,
        min_temp: float,
        max_temp: float,
        now: datetime,
    ):
        self.calls.append({"store_id": store_id, "min_temp": min_temp, "max_temp": max_temp, "now": now})
        return self.updated_range


def current_session() -> MobileSession:
    return MobileSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )


def test_update_store_temperature_range_updates_store_scoped_active_policy():
    repo = FakeControlPolicyRepository(FakeTemperatureRange(min_c=24.0, max_c=27.0))
    now = datetime(2026, 8, 1, 3, 0, tzinfo=timezone.utc)
    usecase = UpdateStoreTemperatureRangeUsecase(repo, clock=lambda: now)
    session = current_session()

    result = usecase.execute(session=session, min_c=24.0, max_c=27.0)

    # `store_id` 는 **UUID 로 넘어간다** — 세션이 든 `str` 을 유스케이스가 한 번 변환한다.
    # 그 변환이 실제로 일어나는지를 여기서 잰다(포트가 `str` 을 받던 시절로 되돌아가면
    # 이 assert 가 먼저 빨개진다).
    assert repo.calls == [
        {
            "store_id": UUID(session.store_id),
            "min_temp": 24.0,
            "max_temp": 27.0,
            "now": now,
        }
    ]
    # 값객체를 그대로 흘리지 않는다 — 봉투(`TemperatureRangeUpdateResult`)에 담겨 나온다.
    assert result.temperature_range.min_c == 24.0
    assert result.temperature_range.max_c == 27.0
    assert result.message == "다음 자동제어 판단부터 반영됩니다"


def test_update_store_temperature_range_rejects_reversed_range():
    usecase = UpdateStoreTemperatureRangeUsecase(FakeControlPolicyRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(session=current_session(), min_c=28.0, max_c=24.0)

    assert exc_info.value.error_code == MobileErrorCode.INVALID_MOBILE_TEMPERATURE_RANGE


def test_update_store_temperature_range_rejects_values_outside_safe_hvac_range():
    usecase = UpdateStoreTemperatureRangeUsecase(FakeControlPolicyRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(session=current_session(), min_c=10.0, max_c=27.0)

    assert exc_info.value.error_code == MobileErrorCode.INVALID_MOBILE_TEMPERATURE_RANGE


def test_update_store_temperature_range_rejects_max_above_safe_ceiling():
    usecase = UpdateStoreTemperatureRangeUsecase(FakeControlPolicyRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(session=current_session(), min_c=24.0, max_c=31.0)

    assert exc_info.value.error_code == MobileErrorCode.INVALID_MOBILE_TEMPERATURE_RANGE


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_update_store_temperature_range_rejects_non_finite_values(bad):
    usecase = UpdateStoreTemperatureRangeUsecase(FakeControlPolicyRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(session=current_session(), min_c=bad, max_c=27.0)

    assert exc_info.value.error_code == MobileErrorCode.INVALID_MOBILE_TEMPERATURE_RANGE


def test_update_store_temperature_range_raises_when_active_policy_does_not_exist():
    usecase = UpdateStoreTemperatureRangeUsecase(FakeControlPolicyRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(session=current_session(), min_c=24.0, max_c=27.0)

    assert exc_info.value.error_code == MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND
