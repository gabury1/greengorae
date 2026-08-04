from dataclasses import dataclass

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import (
    get_current_session,
    get_current_settings_session,
    get_update_mobile_temperature_range_usecase,
)
from app.common.error import AppException, AuthErrorCode
from app.core.application.store.settings.result.temperature_range_result import (
    TemperatureRangeResult,
)
from app.core.application.store.settings.update_store_temperature_range_usecase import (
    TemperatureRangeUpdateResult,
)
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.auth import MobileSession


@dataclass
class FakeUpdatedRange:
    min_c: float
    max_c: float


class FakeUpdateTemperatureRangeUsecase:
    def __init__(self):
        self.calls = []

    def execute(self, session: MobileSession, min_c: float, max_c: float):
        self.calls.append((session, min_c, max_c))
        return TemperatureRangeUpdateResult(
            temperature_range=TemperatureRangeResult(min_c=min_c, max_c=max_c)
        )


def build_test_client(usecase: FakeUpdateTemperatureRangeUsecase) -> TestClient:
    app = FastAPI()
    app.include_router(api_v1_router)
    app.dependency_overrides[get_current_session] = lambda: (_ for _ in ()).throw(
        AppException(AuthErrorCode.AUTH_STORE_NOT_ACTIVE)
    )
    app.dependency_overrides[get_current_settings_session] = lambda: MobileSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )
    app.dependency_overrides[get_update_mobile_temperature_range_usecase] = lambda: usecase
    return TestClient(app)


def test_put_temperature_range_returns_success_envelope():
    usecase = FakeUpdateTemperatureRangeUsecase()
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
    assert len(usecase.calls) == 1
    _, min_c, max_c = usecase.calls[0]
    assert min_c == 24.0
    assert max_c == 27.0
