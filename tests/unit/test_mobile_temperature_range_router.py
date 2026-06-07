from dataclasses import dataclass

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import (
    get_current_session,
    get_update_mobile_temperature_range_usecase,
)
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.auth import CurrentSession


@dataclass
class FakeMobileTemperatureRange:
    min_c: float
    max_c: float


class FakeUpdateMobileTemperatureRangeUsecase:
    def __init__(self):
        self.calls = []

    def execute(self, session: CurrentSession, request):
        self.calls.append({"session": session, "request": request})
        return FakeMobileTemperatureRange(min_c=request.min_c, max_c=request.max_c)


def build_test_client(usecase: FakeUpdateMobileTemperatureRangeUsecase) -> TestClient:
    app = FastAPI()
    app.include_router(api_v1_router)
    app.dependency_overrides[get_current_session] = lambda: CurrentSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )
    app.dependency_overrides[get_update_mobile_temperature_range_usecase] = lambda: usecase
    return TestClient(app)


def test_mobile_temperature_range_endpoint_returns_success_envelope():
    usecase = FakeUpdateMobileTemperatureRangeUsecase()
    client = build_test_client(usecase)

    response = client.put(
        "/api/v1/mobile/settings/temperature-range",
        json={"min_c": 24.0, "max_c": 27.0},
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": 200,
        "data": {
            "temperature_range": {"min_c": 24.0, "max_c": 27.0},
            "message": "다음 자동제어 판단부터 반영됩니다",
        },
        "message": None,
    }
    assert usecase.calls[0]["session"].store_id == "018ff6f2-7b4a-7000-8d84-54c93f5b8a68"
    assert usecase.calls[0]["request"].min_c == 24.0
    assert usecase.calls[0]["request"].max_c == 27.0
