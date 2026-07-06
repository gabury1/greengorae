from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import (
    get_create_store_invitation_usecase,
    get_dashboard_admin_session,
)
from app.common.error import AppException, DashboardErrorCode
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.ports.auth_repository import StoreInvitationIssued
from app.core.ports.dashboard_auth import DashboardAdminSession

STORE_ID = UUID("22222222-2222-7222-8222-222222222222")


class FakeCreateStoreInvitationUsecase:
    def __init__(self, result=None, error=None):
        self.calls = []
        self._result = result
        self._error = error

    def execute(self, store_id, created_by_member_id):
        self.calls.append((store_id, created_by_member_id))
        if self._error is not None:
            raise self._error
        return self._result


def build_client(usecase) -> TestClient:
    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    app.dependency_overrides[get_dashboard_admin_session] = lambda: DashboardAdminSession(
        member_id="11111111-1111-7111-8111-111111111111",
        email="admin@example.com",
    )
    app.dependency_overrides[get_create_store_invitation_usecase] = lambda: usecase
    return TestClient(app)


def test_issue_invitation_returns_connection_key_envelope():
    usecase = FakeCreateStoreInvitationUsecase(
        result=StoreInvitationIssued(
            store_id=STORE_ID,
            connection_key="ABCDEFGHJKMNPQRS",
            invite_role="owner",
            expires_at="2026-07-13T00:00:00+00:00",
        )
    )
    client = build_client(usecase)

    response = client.post(f"/api/v1/dashboard/stores/{STORE_ID}/invitations")

    assert response.status_code == 200
    assert response.json() == {
        "status": 200,
        "data": {
            "store_id": str(STORE_ID),
            "connection_key": "ABCDEFGHJKMNPQRS",
            "invite_role": "owner",
            "expires_at": "2026-07-13T00:00:00+00:00",
        },
        "message": None,
    }
    # router가 path param을 UUID로 파싱해 그대로 usecase에 넘긴다
    assert usecase.calls[0][0] == STORE_ID
    assert usecase.calls[0][1] == "11111111-1111-7111-8111-111111111111"


def test_issue_invitation_non_uuid_store_id_returns_422():
    usecase = FakeCreateStoreInvitationUsecase()
    client = build_client(usecase)

    response = client.post("/api/v1/dashboard/stores/store-1/invitations")

    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert usecase.calls == []


def test_issue_invitation_owner_exists_returns_409():
    usecase = FakeCreateStoreInvitationUsecase(
        error=AppException(DashboardErrorCode.STORE_OWNER_ALREADY_EXISTS)
    )
    client = build_client(usecase)

    response = client.post(f"/api/v1/dashboard/stores/{STORE_ID}/invitations")

    assert response.status_code == 409
    assert response.json()["code"] == "STORE_OWNER_ALREADY_EXISTS"


def test_issue_invitation_not_connectable_store_returns_409():
    usecase = FakeCreateStoreInvitationUsecase(
        error=AppException(DashboardErrorCode.STORE_NOT_CONNECTABLE)
    )
    client = build_client(usecase)

    response = client.post(f"/api/v1/dashboard/stores/{STORE_ID}/invitations")

    assert response.status_code == 409
    assert response.json()["code"] == "STORE_NOT_CONNECTABLE"


def test_issue_invitation_rate_limited_returns_429():
    usecase = FakeCreateStoreInvitationUsecase(
        error=AppException(DashboardErrorCode.INVITATION_RATE_LIMITED)
    )
    client = build_client(usecase)

    response = client.post(f"/api/v1/dashboard/stores/{STORE_ID}/invitations")

    assert response.status_code == 429
    assert response.json()["code"] == "INVITATION_RATE_LIMITED"
