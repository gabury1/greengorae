from dataclasses import dataclass

import pytest

from app.common.error import AppException, MobileErrorCode
from app.core.application.auth import MobileSession
from app.core.application.store import GetStoreSettingsUsecase


@dataclass
class FakeStoreSettings:
    business_hours: dict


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


def test_get_store_settings_reads_store_scoped_business_hours():
    settings = FakeStoreSettings(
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
    queries = FakeStoreSettingsQueries(settings)
    usecase = GetStoreSettingsUsecase(queries)
    session = MobileSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )

    result = usecase.execute(session)

    assert queries.calls == [session.store_id]
    assert result.business_hours["weekly"]["mon"] == {"open": "09:00", "close": "22:00"}


def test_get_store_settings_raises_when_store_settings_do_not_exist():
    usecase = GetStoreSettingsUsecase(FakeStoreSettingsQueries(None))
    session = MobileSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )

    with pytest.raises(AppException) as exc_info:
        usecase.execute(session)

    assert exc_info.value.error_code == MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND
