from dataclasses import dataclass

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import (
    get_current_session,
    get_current_settings_session,
    get_mobile_settings_usecase,
)
from app.common.error import AppException, AuthErrorCode
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.auth import CurrentSession


@dataclass
class FakeTemperatureRange:
    min_c: float
    max_c: float


@dataclass
class FakeStoreSettings:
    temperature_range: FakeTemperatureRange
    business_hours: dict


class FakeGetStoreSettingsUsecase:
    def __init__(self):
        self.calls = []

    def execute(self, session: CurrentSession):
        self.calls.append(session)
        return FakeStoreSettings(
            temperature_range=FakeTemperatureRange(min_c=24.0, max_c=27.0),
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


def build_test_client(usecase: FakeGetStoreSettingsUsecase) -> TestClient:
    app = FastAPI()
    app.include_router(api_v1_router)
    app.dependency_overrides[get_current_session] = lambda: (_ for _ in ()).throw(
        AppException(AuthErrorCode.AUTH_STORE_NOT_ACTIVE)
    )
    app.dependency_overrides[get_current_settings_session] = lambda: CurrentSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )
    app.dependency_overrides[get_mobile_settings_usecase] = lambda: usecase
    return TestClient(app)


def test_mobile_settings_endpoint_returns_success_envelope():
    usecase = FakeGetStoreSettingsUsecase()
    client = build_test_client(usecase)

    response = client.get("/api/v1/mobile/settings")

    assert response.status_code == 200
    assert response.json() == {
        "status": 200,
        "data": {
            "temperature_range": {"min_c": 24.0, "max_c": 27.0},
            "business_hours": {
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
        },
        "message": None,
    }
    assert usecase.calls[0].store_id == "018ff6f2-7b4a-7000-8d84-54c93f5b8a68"


class FakeGetStoreSettingsUsecaseWithoutPolicy:
    def execute(self, session: CurrentSession):
        return FakeStoreSettings(
            temperature_range=None,
            business_hours={
                "weekly": {
                    "mon": None,
                    "tue": None,
                    "wed": None,
                    "thu": None,
                    "fri": None,
                    "sat": None,
                    "sun": None,
                },
                "overrides": [],
            },
        )


def test_mobile_settings_returns_null_temperature_range_without_policy():
    client = build_test_client(FakeGetStoreSettingsUsecaseWithoutPolicy())

    response = client.get("/api/v1/mobile/settings")

    assert response.status_code == 200
    data = response.json()["data"]
    # explicit null, key present (stable JSON shape for the mobile client)
    assert "temperature_range" in data
    assert data["temperature_range"] is None
    assert data["business_hours"]["overrides"] == []


class FakeGetStoreSettingsUsecaseWithoutBusinessHours:
    def execute(self, session: CurrentSession):
        return FakeStoreSettings(
            temperature_range=None,
            business_hours=None,
        )


def test_mobile_settings_returns_null_business_hours_when_not_configured():
    client = build_test_client(FakeGetStoreSettingsUsecaseWithoutBusinessHours())

    response = client.get("/api/v1/mobile/settings")

    assert response.status_code == 200
    data = response.json()["data"]
    # 미설정 store는 빈 weekly(전 요일 휴무처럼 보이는 값)가 아니라 명시적 null
    assert "business_hours" in data
    assert data["business_hours"] is None
