from dataclasses import dataclass

import pytest

from app.common.error import AppException, MobileErrorCode
from app.core.application.auth import CurrentSession
from app.core.application.mobile import GetMobileSettingsUsecase


@dataclass
class FakeMobileTemperatureRange:
    min_c: float
    max_c: float


@dataclass
class FakeMobileSettings:
    temperature_range: FakeMobileTemperatureRange
    business_hours: dict


class FakeMobileSettingsRepository:
    def __init__(self, settings):
        self.settings = settings
        self.calls = []

    def get_mobile_settings(self, store_id: str):
        self.calls.append(store_id)
        return self.settings


def test_get_mobile_settings_reads_store_scoped_policy_and_business_hours():
    settings = FakeMobileSettings(
        temperature_range=FakeMobileTemperatureRange(min_c=24.0, max_c=27.0),
        business_hours={
            "weekly": {
                "mon": {"open": "09:00", "close": "22:00"},
                "tue": {"open": "09:00", "close": "22:00"},
                "wed": {"open": "09:00", "close": "22:00"},
                "thu": {"open": "09:00", "close": "22:00"},
                "fri": {"open": "09:00", "close": "23:00"},
                "sat": {"open": "10:00", "close": "23:00"},
                "sun": None,
            },
            "overrides": [],
        },
    )
    repo = FakeMobileSettingsRepository(settings)
    usecase = GetMobileSettingsUsecase(repo)
    session = CurrentSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )

    result = usecase.execute(session)

    assert repo.calls == [session.store_id]
    assert result.temperature_range.min_c == 24.0
    assert result.temperature_range.max_c == 27.0
    assert result.business_hours["weekly"]["mon"] == {"open": "09:00", "close": "22:00"}


def test_get_mobile_settings_raises_when_store_settings_do_not_exist():
    usecase = GetMobileSettingsUsecase(FakeMobileSettingsRepository(None))
    session = CurrentSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )

    with pytest.raises(AppException) as exc_info:
        usecase.execute(session)

    assert exc_info.value.error_code == MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND
