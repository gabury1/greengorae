from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import (
    get_current_session,
    get_current_settings_session,
    get_update_mobile_business_hours_usecase,
)
from app.common.error import AppException, AuthErrorCode
from app.core.application.store.settings.result.business_hours_result import BusinessHoursResult
from app.core.domain.models.store.values.business_hours import BusinessHours
from app.core.application.store.settings.update_store_business_hours_usecase import (
    BusinessHoursUpdateResult,
)
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.auth import MobileSession


class FakeUpdateMobileBusinessHoursUsecase:
    def __init__(self):
        self.calls = []

    def execute(self, session: MobileSession, weekly, overrides):
        self.calls.append({"session": session, "weekly": weekly, "overrides": overrides})
        return BusinessHoursUpdateResult(
            business_hours=BusinessHoursResult.of(
                BusinessHours.model_validate(
                    {
                        "weekly": {
                            "mon": {"open": "09:00", "close": "22:00"},
                            "tue": {"open": "09:00", "close": "22:00"},
                            "wed": {"open": "09:00", "close": "22:00"},
                            "thu": {"open": "09:00", "close": "22:00"},
                            "fri": {"open": "09:00", "close": "23:00"},
                            "sat": {"open": "00:00", "close": "24:00"},
                            "sun": None,
                        },
                        "overrides": [
                            {"date": "2026-09-24", "closed": True, "reason": "holiday"},
                            {"date": "2026-09-25", "open": "12:00", "close": "18:00"},
                        ],
                    }
                )
            )
        )


def build_test_client(usecase: FakeUpdateMobileBusinessHoursUsecase) -> TestClient:
    app = FastAPI()
    app.include_router(api_v1_router)
    app.dependency_overrides[get_current_session] = lambda: (_ for _ in ()).throw(
        AppException(AuthErrorCode.STORE_NOT_ACTIVE)
    )
    app.dependency_overrides[get_current_settings_session] = lambda: MobileSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )
    app.dependency_overrides[get_update_mobile_business_hours_usecase] = lambda: usecase
    return TestClient(app)


def test_mobile_business_hours_endpoint_returns_success_envelope():
    usecase = FakeUpdateMobileBusinessHoursUsecase()
    client = build_test_client(usecase)

    response = client.put(
        "/api/v1/mobile/settings/business-hours",
        json={
            "weekly": {
                "mon": {"open": "09:00", "close": "22:00"},
                "tue": {"open": "09:00", "close": "22:00"},
                "wed": {"open": "09:00", "close": "22:00"},
                "thu": {"open": "09:00", "close": "22:00"},
                "fri": {"open": "09:00", "close": "23:00"},
                "sat": {"open": "00:00", "close": "24:00"},
                "sun": None,
            },
            "overrides": [
                {"date": "2026-09-25", "open": "12:00", "close": "18:00"},
                {"date": "2026-09-24", "closed": True, "reason": "holiday"},
            ],
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": 200,
        "data": {
            "business_hours": {
                "weekly": {
                    "mon": {"open": "09:00", "close": "22:00"},
                    "tue": {"open": "09:00", "close": "22:00"},
                    "wed": {"open": "09:00", "close": "22:00"},
                    "thu": {"open": "09:00", "close": "22:00"},
                    "fri": {"open": "09:00", "close": "23:00"},
                    "sat": {"open": "00:00", "close": "24:00"},
                    "sun": None,
                },
                "overrides": [
                    {"date": "2026-09-24", "closed": True, "reason": "holiday", "open": None, "close": None},
                    {"date": "2026-09-25", "closed": None, "reason": None, "open": "12:00", "close": "18:00"},
                ],
            },
            "message": "다음 자동제어 판단부터 반영됩니다",
        },
        "message": None,
    }
    assert usecase.calls[0]["session"].store_id == "018ff6f2-7b4a-7000-8d84-54c93f5b8a68"
    # 라우터가 request를 통째로 넘기지 않고 weekly/overrides로 풀어 넘기는지 확인
    assert usecase.calls[0]["weekly"].mon.open == "09:00"
    assert [str(override.date) for override in usecase.calls[0]["overrides"]] == [
        "2026-09-25",
        "2026-09-24",
    ]


def test_mobile_business_hours_endpoint_rejects_extra_weekday_key():
    client = build_test_client(FakeUpdateMobileBusinessHoursUsecase())

    response = client.put(
        "/api/v1/mobile/settings/business-hours",
        json={
            "weekly": {
                "mon": {"open": "09:00", "close": "22:00"},
                "tue": {"open": "09:00", "close": "22:00"},
                "wed": {"open": "09:00", "close": "22:00"},
                "thu": {"open": "09:00", "close": "22:00"},
                "fri": {"open": "09:00", "close": "23:00"},
                "sat": {"open": "00:00", "close": "24:00"},
                "sun": None,
                "holiday": None,
            },
            "overrides": [],
        },
    )

    assert response.status_code == 422


def test_mobile_business_hours_endpoint_rejects_missing_weekday_key():
    client = build_test_client(FakeUpdateMobileBusinessHoursUsecase())

    response = client.put(
        "/api/v1/mobile/settings/business-hours",
        json={
            "weekly": {
                "mon": {"open": "09:00", "close": "22:00"},
                "tue": {"open": "09:00", "close": "22:00"},
                "wed": {"open": "09:00", "close": "22:00"},
                "thu": {"open": "09:00", "close": "22:00"},
                "fri": {"open": "09:00", "close": "23:00"},
                "sat": {"open": "00:00", "close": "24:00"},
            },
            "overrides": [],
        },
    )

    assert response.status_code == 422
