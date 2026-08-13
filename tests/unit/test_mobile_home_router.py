from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import get_current_session, get_mobile_home_usecase
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.auth import MobileSession


class FakeGetMobileHomeUsecase:
    def __init__(self):
        self.calls = []

    def execute(self, session: MobileSession):
        self.calls.append(session)
        return {
            "store": {"id": "018ff6f2-7b4a-7000-8d84-54c93f5b8a68", "name": "A PC방"},
            "automation": {
                "status": "running",
                "label": "자동제어 중",
                "pause_reflected_at": None,
            },
            "sensor_status": {
                "temperature_c": 25.1,
                "humidity_percent": 48.0,
                "last_sensor_seen_at": "2026-06-07T11:57:00+00:00",
            },
            "comfort": {
                "status": "comfortable",
                "message": "쾌적함을 유지하며 운영 중입니다",
            },
            "control": {"last_applied_at": "2026-06-07T11:40:00+00:00"},
            "freshness": {
                "status": "fresh",
                "last_sensor_seen_at": "2026-06-07T11:57:00+00:00",
                "server_time": "2026-06-07T12:00:00+00:00",
                "message": None,
            },
            "savings_estimate": {
                "period": "today",
                "estimated_kwh": None,
                "avoided_runtime_min": None,
                "rated_power_kw": None,
                "ac_count": 2,
                "confidence": "insufficient_data",
                "method": "insufficient_data",
                "basis": "전력량계 실측 데이터가 없어 추정하지 않았습니다",
                "is_metered": False,
            },
            "quick_alert": None,
            "aircons": [
                {
                    "id": "018ff6f2-7b4a-7000-8d84-54c93f5b8a70",
                    "name": "1층 홀",
                    "temperature_c": 25.5,
                    "humidity_percent": 47.0,
                    "co2_ppm": None,
                    "comfort_status": "comfortable",
                    "automation_status": "running",
                    "last_sensor_seen_at": "2026-06-07T11:58:00+00:00",
                },
            ],
            "server_time": "2026-06-07T12:00:00+00:00",
        }


def build_test_client(usecase: FakeGetMobileHomeUsecase) -> TestClient:
    app = FastAPI()
    app.include_router(api_v1_router)
    app.dependency_overrides[get_current_session] = lambda: MobileSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )
    app.dependency_overrides[get_mobile_home_usecase] = lambda: usecase
    return TestClient(app)


def test_mobile_home_endpoint_returns_success_envelope():
    usecase = FakeGetMobileHomeUsecase()
    client = build_test_client(usecase)

    response = client.get("/api/v1/mobile/home")

    assert response.status_code == 200
    assert response.json() == {
        "status": 200,
        "data": {
            "store": {"id": "018ff6f2-7b4a-7000-8d84-54c93f5b8a68", "name": "A PC방"},
            "automation": {
                "status": "running",
                "label": "자동제어 중",
                "pause_reflected_at": None,
            },
            "sensor_status": {
                "temperature_c": 25.1,
                "humidity_percent": 48.0,
                "last_sensor_seen_at": "2026-06-07T11:57:00+00:00",
            },
            "comfort": {
                "status": "comfortable",
                "message": "쾌적함을 유지하며 운영 중입니다",
            },
            "control": {"last_applied_at": "2026-06-07T11:40:00+00:00"},
            "freshness": {
                "status": "fresh",
                "last_sensor_seen_at": "2026-06-07T11:57:00+00:00",
                "server_time": "2026-06-07T12:00:00+00:00",
                "message": None,
            },
            "savings_estimate": {
                "period": "today",
                "estimated_kwh": None,
                "avoided_runtime_min": None,
                "rated_power_kw": None,
                "ac_count": 2,
                "confidence": "insufficient_data",
                "method": "insufficient_data",
                "basis": "전력량계 실측 데이터가 없어 추정하지 않았습니다",
                "is_metered": False,
            },
            "quick_alert": None,
            "aircons": [
                {
                    "id": "018ff6f2-7b4a-7000-8d84-54c93f5b8a70",
                    "name": "1층 홀",
                    "temperature_c": 25.5,
                    "humidity_percent": 47.0,
                    "co2_ppm": None,
                    "comfort_status": "comfortable",
                    "automation_status": "running",
                    "last_sensor_seen_at": "2026-06-07T11:58:00+00:00",
                },
            ],
            "server_time": "2026-06-07T12:00:00+00:00",
        },
        "message": None,
    }
    assert usecase.calls[0].store_id == "018ff6f2-7b4a-7000-8d84-54c93f5b8a68"
