"""사장님 설정 조회가 무엇을 돌려주는지 재는 그물.

전에는 이 유즈케이스가 조회 투영을 그대로 흘리고 `business_hours` 가 스키마 없는 `dict`
였다. 그래서 `{}` 하나가 저장돼 있으면 `GET /mobile/settings` 가 500 이었고
(`_business_hours_response` 가 7요일 키를 전제하고 읽었다), 그 방어라고 적힌 상수
`EMPTY_BUSINESS_HOURS` 는 **반대편 쓰기 유즈케이스에 도달 불가인 채** 있었다.

2026-08-04 에 투영을 타입 있는 `BusinessHoursView` 로 올리고 관용 파싱을 어댑터로,
7요일 정규화를 `BusinessHoursResult.of` 로 옮겼다. 이 파일은 그 계약을 잡는다 —
**어떤 저장 모양이 와도 응답에 요일 일곱이 나간다.**
"""

import pytest

from app.common.error import AppException, MobileErrorCode
from app.core.application.auth import MobileSession
from app.core.application.store import GetStoreSettingsUsecase
from app.core.application.store.settings.result.business_hours_result import WEEKDAY_KEYS
from app.core.domain.models.control.values.temperature_range import TemperatureRange
from app.core.ports.contracts.store import BusinessHoursView, StoreSettingsView

SESSION = MobileSession(
    member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
    store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
    store_role="owner",
)
WEEKLY = {
    "mon": {"open": "09:00", "close": "22:00"},
    "tue": {"open": "09:00", "close": "22:00"},
    "wed": {"open": "09:00", "close": "22:00"},
    "thu": {"open": "09:00", "close": "22:00"},
    "fri": {"open": "09:00", "close": "23:00"},
    "sat": {"open": "10:00", "close": "23:00"},
    "sun": None,
}


class FakeStoreSettingsQueries:
    """조회 포트 `StoreQueries.get_settings` 만 채운 fake.

    이 유스케이스는 정본이 아니라 조회 갈래를 쓴다 — stores ⨝ control_policies 투영이라
    엔티티 하나로 답할 수 없다.
    """

    def __init__(self, settings):
        self.settings = settings
        self.calls = []

    def get_settings(self, store_id: str):
        self.calls.append(store_id)
        return self.settings


def settings_with(business_hours=None, temperature_range=None) -> StoreSettingsView:
    return StoreSettingsView(business_hours=business_hours, temperature_range=temperature_range)


def test_get_store_settings_reads_store_scoped_business_hours():
    queries = FakeStoreSettingsQueries(
        settings_with(business_hours=BusinessHoursView.model_validate({"weekly": WEEKLY, "overrides": []}))
    )
    usecase = GetStoreSettingsUsecase(queries)

    result = usecase.execute(session=SESSION)

    assert queries.calls == [SESSION.store_id]
    assert result.business_hours is not None
    assert result.business_hours.weekly.mon is not None
    assert result.business_hours.weekly.mon.open == "09:00"
    assert result.business_hours.weekly.mon.close == "22:00"
    assert result.business_hours.weekly.sun is None  # 쉬는 요일은 키가 남고 값만 비운다


def test_get_store_settings_moves_projection_into_result():
    """조회 투영을 그대로 흘리지 않는다 — 값이 같아도 타입이 달라야 한다."""
    view = BusinessHoursView.model_validate({"weekly": WEEKLY, "overrides": []})
    queries = FakeStoreSettingsQueries(settings_with(business_hours=view))

    result = usecase_result(queries)

    assert result.business_hours is not view
    assert not isinstance(result.business_hours, BusinessHoursView)


def test_get_store_settings_moves_temperature_range_out_of_the_value_object():
    """도메인 값객체(`TemperatureRange`)도 그대로 나가지 않는다."""
    value = TemperatureRange(min_c=22.0, max_c=26.0)
    queries = FakeStoreSettingsQueries(settings_with(temperature_range=value))

    result = usecase_result(queries)

    assert result.temperature_range is not None
    assert not isinstance(result.temperature_range, TemperatureRange)
    assert (result.temperature_range.min_c, result.temperature_range.max_c) == (22.0, 26.0)


@pytest.mark.parametrize(
    "stored",
    [
        pytest.param({}, id="빈-dict"),
        pytest.param({"weekly": None, "overrides": []}, id="weekly-가-null"),
        pytest.param({"weekly": {"mon": {"open": "09:00", "close": "22:00"}}}, id="요일-키-하나뿐"),
        pytest.param({"weekly": {}, "overrides": []}, id="weekly-가-빈-dict"),
    ],
)
def test_get_store_settings_always_returns_seven_weekday_keys(stored):
    """저장 모양이 어떻든 응답에는 요일 일곱이 나간다.

    전에는 이 자리가 500 이었다 — `{}` 를 읽는 순간 7요일 키를 전제한 조립이 깨졌다.
    그물이 0건이라 아무도 못 잡았다.
    """
    queries = FakeStoreSettingsQueries(settings_with(business_hours=BusinessHoursView.model_validate(stored)))

    result = usecase_result(queries)

    assert result.business_hours is not None
    weekly = result.business_hours.weekly
    assert all(hasattr(weekly, day) for day in WEEKDAY_KEYS)
    assert set(weekly.model_dump().keys()) == set(WEEKDAY_KEYS)


def test_get_store_settings_keeps_unset_business_hours_as_none():
    """영업시간을 한 번도 저장하지 않은 매장은 None 이다 — 빈 weekly 로 위장하지 않는다."""
    result = usecase_result(FakeStoreSettingsQueries(settings_with()))

    assert result.business_hours is None
    assert result.temperature_range is None


def test_get_store_settings_raises_when_store_settings_do_not_exist():
    usecase = GetStoreSettingsUsecase(FakeStoreSettingsQueries(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(session=SESSION)

    assert exc_info.value.error_code == MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND


def usecase_result(queries):
    return GetStoreSettingsUsecase(queries).execute(session=SESSION)
