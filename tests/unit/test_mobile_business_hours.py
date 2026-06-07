import pytest
from pydantic import ValidationError

from app.common.error import AppException, MobileErrorCode
from app.core.adapters.inbound.dto.mobile_request import BusinessHoursRequest
from app.core.application.auth import CurrentSession
from app.core.application.mobile import UpdateMobileBusinessHoursUsecase


class FakeBusinessHoursRepository:
    def __init__(self, updated_business_hours):
        self.updated_business_hours = updated_business_hours
        self.calls = []

    def update_mobile_business_hours(self, store_id: str, business_hours: dict):
        self.calls.append({"store_id": store_id, "business_hours": business_hours})
        return self.updated_business_hours


def current_session() -> CurrentSession:
    return CurrentSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )


def valid_weekly() -> dict:
    return {
        "mon": {"open": "09:00", "close": "22:00"},
        "tue": {"open": "09:00", "close": "22:00"},
        "wed": {"open": "09:00", "close": "22:00"},
        "thu": {"open": "09:00", "close": "22:00"},
        "fri": {"open": "09:00", "close": "23:00"},
        "sat": {"open": "00:00", "close": "24:00"},
        "sun": None,
    }


def make_request(weekly: dict | None = None, overrides: list[dict] | None = None):
    return BusinessHoursRequest(
        weekly=weekly if weekly is not None else valid_weekly(),
        overrides=overrides if overrides is not None else [],
    )


def test_update_mobile_business_hours_normalizes_and_persists_store_scoped_hours():
    updated = {
        "weekly": valid_weekly(),
        "overrides": [
            {"date": "2026-09-24", "closed": True, "reason": "holiday"},
            {"date": "2026-09-25", "open": "12:00", "close": "18:00"},
        ],
    }
    repo = FakeBusinessHoursRepository(updated)
    usecase = UpdateMobileBusinessHoursUsecase(repo)
    request = make_request(
        weekly={**valid_weekly(), "sun": {"open": None, "close": None}},
        overrides=[
            {"date": "2026-09-25", "open": "12:00", "close": "18:00"},
            {"date": "2026-09-24", "closed": True, "reason": "holiday"},
        ],
    )

    result = usecase.execute(current_session(), request)

    assert repo.calls == [
        {
            "store_id": current_session().store_id,
            "business_hours": updated,
        }
    ]
    assert result == updated


@pytest.mark.parametrize(
    ("weekly", "reason"),
    [
        ({**valid_weekly(), "mon": {"open": "09:00"}}, "partial day"),
        ({**valid_weekly(), "mon": {"open": "24:00", "close": "24:00"}}, "open 24:00"),
        ({**valid_weekly(), "mon": {"open": "22:00", "close": "09:00"}}, "midnight crossing"),
        ({**valid_weekly(), "mon": {"open": "09:00", "close": "09:00"}}, "same open close"),
        ({**valid_weekly(), "mon": {"open": "09:60", "close": "22:00"}}, "bad minute"),
    ],
)
def test_update_mobile_business_hours_rejects_invalid_weekly_rules(weekly, reason):
    usecase = UpdateMobileBusinessHoursUsecase(FakeBusinessHoursRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(current_session(), make_request(weekly=weekly))

    assert exc_info.value.error_code == MobileErrorCode.INVALID_MOBILE_BUSINESS_HOURS, reason


@pytest.mark.parametrize(
    "weekly",
    [
        {k: v for k, v in valid_weekly().items() if k != "sun"},
        {**valid_weekly(), "holiday": None},
    ],
)
def test_mobile_business_hours_request_rejects_missing_or_extra_weekday_keys(weekly):
    with pytest.raises(ValidationError):
        make_request(weekly=weekly)


def test_update_mobile_business_hours_allows_close_24_00_for_24_hour_operation():
    updated = {"weekly": valid_weekly(), "overrides": []}
    repo = FakeBusinessHoursRepository(updated)
    usecase = UpdateMobileBusinessHoursUsecase(repo)

    result = usecase.execute(current_session(), make_request())

    assert result["weekly"]["sat"] == {"open": "00:00", "close": "24:00"}


def test_update_mobile_business_hours_rejects_duplicate_override_dates():
    usecase = UpdateMobileBusinessHoursUsecase(FakeBusinessHoursRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(
            current_session(),
            make_request(
                overrides=[
                    {"date": "2026-09-24", "closed": True},
                    {"date": "2026-09-24", "open": "12:00", "close": "18:00"},
                ],
            ),
        )

    assert exc_info.value.error_code == MobileErrorCode.INVALID_MOBILE_BUSINESS_HOURS


@pytest.mark.parametrize(
    "override",
    [
        {"date": "2026-09-24", "closed": True, "open": "12:00"},
        {"date": "2026-09-24", "closed": False, "open": "12:00"},
        {"date": "2026-09-24", "open": "18:00", "close": "12:00"},
    ],
)
def test_update_mobile_business_hours_rejects_invalid_overrides(override):
    usecase = UpdateMobileBusinessHoursUsecase(FakeBusinessHoursRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(current_session(), make_request(overrides=[override]))

    assert exc_info.value.error_code == MobileErrorCode.INVALID_MOBILE_BUSINESS_HOURS


def test_update_mobile_business_hours_raises_when_store_settings_do_not_exist():
    usecase = UpdateMobileBusinessHoursUsecase(FakeBusinessHoursRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(current_session(), make_request())

    assert exc_info.value.error_code == MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND
