from datetime import datetime, timezone
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import get_create_mobile_feedback_usecase, get_current_session
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.auth import CurrentSession
from app.core.domain.models import ComfortFeedback


class FakeCreateMobileFeedbackUsecase:
    def __init__(self):
        self.calls = []

    def execute(self, session: CurrentSession, request):
        self.calls.append({"session": session, "request": request})
        return ComfortFeedback(
            id=UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a66"),
            store_id=UUID(session.store_id),
            member_id=UUID(session.member_id),
            feedback_type="TOO_HOT",
            created_at=datetime(2026, 6, 7, 12, 30, tzinfo=timezone.utc),
        )


def build_test_client(usecase: FakeCreateMobileFeedbackUsecase) -> TestClient:
    app = FastAPI()
    app.include_router(api_v1_router)
    app.dependency_overrides[get_current_session] = lambda: CurrentSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )
    app.dependency_overrides[get_create_mobile_feedback_usecase] = lambda: usecase
    return TestClient(app)


def test_mobile_feedback_endpoint_returns_success_envelope():
    usecase = FakeCreateMobileFeedbackUsecase()
    client = build_test_client(usecase)

    response = client.post("/api/v1/mobile/feedback", json={"type": "hot"})

    assert response.status_code == 200
    assert response.json() == {
        "status": 200,
        "data": {
            "feedback_id": "018ff6f2-7b4a-7000-8d84-54c93f5b8a66",
            "created_at": "2026-06-07T12:30:00+00:00",
        },
        "message": None,
    }
    assert usecase.calls[0]["request"].type == "hot"
    assert usecase.calls[0]["session"].store_id == "018ff6f2-7b4a-7000-8d84-54c93f5b8a68"


def test_mobile_feedback_endpoint_rejects_client_sensor_fields():
    client = build_test_client(FakeCreateMobileFeedbackUsecase())

    response = client.post(
        "/api/v1/mobile/feedback",
        json={"type": "hot", "current_temp_c": 27.4},
    )

    assert response.status_code == 422
