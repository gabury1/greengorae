from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import get_current_session, get_mobile_recent_events_usecase
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.auth import CurrentSession


class FakeGetMobileRecentEventsUsecase:
    def __init__(self):
        self.calls = []

    def execute(self, session: CurrentSession, limit: int, cursor: str | None):
        self.calls.append({"session": session, "limit": limit, "cursor": cursor})
        return {
            "items": [
                {
                    "id": "comfort_feedback:feedback-1",
                    "event_type": "comfort_feedback_reflected",
                    "created_at": "2026-06-07T12:00:00+00:00",
                    "location": None,
                    "action": "더워요 요청 반영",
                    "status": "reflected",
                    "title": "더워요 요청이 반영됐습니다",
                    "body": "더워요 요청이 시스템에 반영됐습니다.",
                    "detail_rows": [
                        {"label": "발생 시각", "value": "2026-06-07T12:00:00+00:00"},
                        {"label": "동작", "value": "더워요 요청 반영"},
                        {"label": "상태", "value": "요청 반영"},
                    ],
                }
            ],
            "next_cursor": "next-cursor",
        }


def build_test_client(usecase: FakeGetMobileRecentEventsUsecase) -> TestClient:
    app = FastAPI()
    app.include_router(api_v1_router)
    app.dependency_overrides[get_current_session] = lambda: CurrentSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )
    app.dependency_overrides[get_mobile_recent_events_usecase] = lambda: usecase
    return TestClient(app)


def test_mobile_recent_events_endpoint_returns_success_envelope_and_default_limit():
    usecase = FakeGetMobileRecentEventsUsecase()
    client = build_test_client(usecase)

    response = client.get("/api/v1/mobile/recent-events")

    assert response.status_code == 200
    assert response.json() == {
        "status": 200,
        "data": {
            "items": [
                {
                    "id": "comfort_feedback:feedback-1",
                    "event_type": "comfort_feedback_reflected",
                    "created_at": "2026-06-07T12:00:00+00:00",
                    "location": None,
                    "action": "더워요 요청 반영",
                    "status": "reflected",
                    "title": "더워요 요청이 반영됐습니다",
                    "body": "더워요 요청이 시스템에 반영됐습니다.",
                    "detail_rows": [
                        {"label": "발생 시각", "value": "2026-06-07T12:00:00+00:00"},
                        {"label": "동작", "value": "더워요 요청 반영"},
                        {"label": "상태", "value": "요청 반영"},
                    ],
                }
            ],
            "next_cursor": "next-cursor",
        },
        "message": None,
    }
    assert usecase.calls == [
        {
            "session": usecase.calls[0]["session"],
            "limit": 20,
            "cursor": None,
        }
    ]
    assert usecase.calls[0]["session"].store_id == "018ff6f2-7b4a-7000-8d84-54c93f5b8a68"


def test_mobile_recent_events_endpoint_passes_limit_and_cursor():
    usecase = FakeGetMobileRecentEventsUsecase()
    client = build_test_client(usecase)

    response = client.get("/api/v1/mobile/recent-events?limit=2&cursor=abc")

    assert response.status_code == 200
    assert usecase.calls[0]["limit"] == 2
    assert usecase.calls[0]["cursor"] == "abc"


def test_mobile_recent_events_endpoint_rejects_limit_over_50():
    client = build_test_client(FakeGetMobileRecentEventsUsecase())

    response = client.get("/api/v1/mobile/recent-events?limit=51")

    assert response.status_code == 422
