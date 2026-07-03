from dataclasses import dataclass

import pytest

from app.common.error import AppException, MobileErrorCode
from app.core.adapters.inbound.dto.mobile_request import TemperatureRangeRequest
from app.core.application.auth import CurrentSession
from app.core.application.mobile import UpdateMobileTemperatureRangeUsecase


@dataclass
class FakeMobileTemperatureRange:
    min_c: float
    max_c: float


class FakeTemperatureRangeRepository:
    def __init__(self, updated_range):
        self.updated_range = updated_range
        self.calls = []

    def update_mobile_temperature_range(
        self,
        store_id: str,
        min_c: float,
        max_c: float,
    ):
        self.calls.append({"store_id": store_id, "min_c": min_c, "max_c": max_c})
        return self.updated_range


def current_session() -> CurrentSession:
    return CurrentSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )


def test_update_mobile_temperature_range_updates_store_scoped_active_policy():
    repo = FakeTemperatureRangeRepository(
        FakeMobileTemperatureRange(min_c=24.0, max_c=27.0)
    )
    usecase = UpdateMobileTemperatureRangeUsecase(repo)
    session = current_session()

    result = usecase.execute(session, TemperatureRangeRequest(min_c=24.0, max_c=27.0))

    assert repo.calls == [
        {"store_id": session.store_id, "min_c": 24.0, "max_c": 27.0}
    ]
    assert result.min_c == 24.0
    assert result.max_c == 27.0


def test_update_mobile_temperature_range_rejects_reversed_range():
    usecase = UpdateMobileTemperatureRangeUsecase(FakeTemperatureRangeRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(current_session(), TemperatureRangeRequest(min_c=28.0, max_c=24.0))

    assert exc_info.value.error_code == MobileErrorCode.INVALID_MOBILE_TEMPERATURE_RANGE


def test_update_mobile_temperature_range_rejects_values_outside_safe_hvac_range():
    usecase = UpdateMobileTemperatureRangeUsecase(FakeTemperatureRangeRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(current_session(), TemperatureRangeRequest(min_c=10.0, max_c=27.0))

    assert exc_info.value.error_code == MobileErrorCode.INVALID_MOBILE_TEMPERATURE_RANGE


def test_update_mobile_temperature_range_rejects_max_above_safe_ceiling():
    usecase = UpdateMobileTemperatureRangeUsecase(FakeTemperatureRangeRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(current_session(), TemperatureRangeRequest(min_c=24.0, max_c=31.0))

    assert exc_info.value.error_code == MobileErrorCode.INVALID_MOBILE_TEMPERATURE_RANGE


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_update_mobile_temperature_range_rejects_non_finite_values(bad):
    usecase = UpdateMobileTemperatureRangeUsecase(FakeTemperatureRangeRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(current_session(), TemperatureRangeRequest(min_c=bad, max_c=27.0))

    assert exc_info.value.error_code == MobileErrorCode.INVALID_MOBILE_TEMPERATURE_RANGE


def test_update_mobile_temperature_range_raises_when_active_policy_does_not_exist():
    usecase = UpdateMobileTemperatureRangeUsecase(FakeTemperatureRangeRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(current_session(), TemperatureRangeRequest(min_c=24.0, max_c=27.0))

    assert exc_info.value.error_code == MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND
