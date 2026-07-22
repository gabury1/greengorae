import pytest

from app.common.error import AppException, MobileErrorCode
from app.core.application.auth import CurrentSession
from app.core.application.store import UpdateStoreBusinessHoursUsecase


class FakeBusinessHoursRepository:
    def __init__(self, updated_business_hours):
        self.updated_business_hours = updated_business_hours
        self.calls = []

    def update_store_business_hours(self, store_id: str, business_hours: dict):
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


def make_request(weekly: dict | None = None, overrides: list[dict] | None = None) -> dict:
    """execute(weekly=..., overrides=...) 로 펼칠 인자 dict.

    인바운드 DTO 대신 dict를 쓴다 — application 계층 테스트가 어댑터 스키마에 묶이지 않게.
    그래서 이 파일은 프로덕션이 타는 경로(라우터가 넘기는 pydantic 모델)를 덮지 않는다.
    DTO의 스키마 검증과 DTO→유스케이스 seam은
    tests/unit/test_mobile_business_hours_request.py가 맡는다.
    """
    return {
        "weekly": weekly if weekly is not None else valid_weekly(),
        "overrides": overrides if overrides is not None else [],
    }


def test_update_store_business_hours_normalizes_and_persists_store_scoped_hours():
    updated = {
        "weekly": valid_weekly(),
        "overrides": [
            {"date": "2026-09-24", "closed": True, "reason": "holiday"},
            {"date": "2026-09-25", "open": "12:00", "close": "18:00"},
        ],
    }
    repo = FakeBusinessHoursRepository(updated)
    usecase = UpdateStoreBusinessHoursUsecase(repo)

    result = usecase.execute(
        current_session(),
        **make_request(
            weekly={**valid_weekly(), "sun": {"open": None, "close": None}},
            overrides=[
                {"date": "2026-09-25", "open": "12:00", "close": "18:00"},
                {"date": "2026-09-24", "closed": True, "reason": "holiday"},
            ],
        ),
    )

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
def test_update_store_business_hours_rejects_invalid_weekly_rules(weekly, reason):
    usecase = UpdateStoreBusinessHoursUsecase(FakeBusinessHoursRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(current_session(), **make_request(weekly=weekly))

    assert exc_info.value.error_code == MobileErrorCode.INVALID_MOBILE_BUSINESS_HOURS, reason


@pytest.mark.parametrize(
    "weekly",
    [
        {key: value for key, value in valid_weekly().items() if key != "sun"},
        {**valid_weekly(), "holiday": None},
    ],
)
def test_update_store_business_hours_rejects_missing_or_extra_weekday_keys(weekly):
    usecase = UpdateStoreBusinessHoursUsecase(FakeBusinessHoursRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(current_session(), **make_request(weekly=weekly))

    assert exc_info.value.error_code == MobileErrorCode.INVALID_MOBILE_BUSINESS_HOURS


def test_update_store_business_hours_allows_close_24_00_for_24_hour_operation():
    updated = {"weekly": valid_weekly(), "overrides": []}
    repo = FakeBusinessHoursRepository(updated)
    usecase = UpdateStoreBusinessHoursUsecase(repo)

    result = usecase.execute(current_session(), **make_request())

    assert result["weekly"]["sat"] == {"open": "00:00", "close": "24:00"}


def test_update_store_business_hours_rejects_duplicate_override_dates():
    usecase = UpdateStoreBusinessHoursUsecase(FakeBusinessHoursRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(
            current_session(),
            **make_request(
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
def test_update_store_business_hours_rejects_invalid_overrides(override):
    usecase = UpdateStoreBusinessHoursUsecase(FakeBusinessHoursRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(current_session(), **make_request(overrides=[override]))

    assert exc_info.value.error_code == MobileErrorCode.INVALID_MOBILE_BUSINESS_HOURS


def test_update_store_business_hours_raises_when_store_settings_do_not_exist():
    usecase = UpdateStoreBusinessHoursUsecase(FakeBusinessHoursRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(current_session(), **make_request())

    assert exc_info.value.error_code == MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND
