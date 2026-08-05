from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import (
    get_create_store_usecase,
    get_create_store_invitation_usecase,
    get_dashboard_admin_session,
    get_revoke_store_invitation_usecase,
)
from app.common.error import AppException, MemberErrorCode, StoreErrorCode
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.membership.create_store_invitation_usecase import StoreInvitationIssued
from app.core.application.membership.revoke_store_invitation_usecase import StoreInvitationRevoked
from app.core.application.store.store.create_store_usecase import StoreCreatedResult
from app.core.ports.external.dashboard_auth import DashboardSession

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


class FakeRevokeStoreInvitationUsecase:
    def __init__(self, result=None, error=None):
        self.calls = []
        self._result = result
        self._error = error

    def execute(self, store_id):
        self.calls.append(store_id)
        if self._error is not None:
            raise self._error
        return self._result


class FakeCreateStoreUsecase:
    def __init__(self):
        self.calls = []

    def execute(self, *, name, store_type, address=""):
        self.calls.append({"name": name, "store_type": store_type, "address": address})
        return StoreCreatedResult(id=str(STORE_ID), name=name)


def build_client(usecase, revoke_usecase=None, create_store_usecase=None) -> TestClient:
    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    app.dependency_overrides[get_dashboard_admin_session] = lambda: DashboardSession(
        member_id="11111111-1111-7111-8111-111111111111",
        email="admin@example.com",
        is_platform_admin=True,
    )
    app.dependency_overrides[get_create_store_invitation_usecase] = lambda: usecase
    if create_store_usecase is not None:
        app.dependency_overrides[get_create_store_usecase] = lambda: create_store_usecase
    if revoke_usecase is not None:
        app.dependency_overrides[get_revoke_store_invitation_usecase] = lambda: revoke_usecase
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
            "expires_at": "2026-07-13T00:00:00Z",
        },
        "message": None,
    }
    # router가 path param을 UUID로 파싱해 그대로 usecase에 넘긴다
    assert usecase.calls[0][0] == STORE_ID
    assert usecase.calls[0][1] == "11111111-1111-7111-8111-111111111111"


def test_create_store_can_issue_owner_invitation_in_same_response():
    create_store_usecase = FakeCreateStoreUsecase()
    issue_usecase = FakeCreateStoreInvitationUsecase(
        result=StoreInvitationIssued(
            store_id=STORE_ID,
            connection_key="ABCDEFGH",
            invite_role="owner",
            expires_at="2026-07-13T00:00:00+00:00",
        )
    )
    client = build_client(issue_usecase, create_store_usecase=create_store_usecase)

    response = client.post(
        "/api/v1/dashboard/stores",
        json={
            "name": "신규 매장",
            "store_type": "CAFE",
            "issue_owner_invitation": True,
        },
    )

    assert response.status_code == 201
    assert response.json()["data"] == {
        "id": str(STORE_ID),
        "name": "신규 매장",
        "owner_invitation": {
            "store_id": str(STORE_ID),
            "connection_key": "ABCDEFGH",
            "invite_role": "owner",
            "expires_at": "2026-07-13T00:00:00Z",
        },
    }
    assert create_store_usecase.calls[0]["name"] == "신규 매장"
    assert issue_usecase.calls == [(STORE_ID, "11111111-1111-7111-8111-111111111111")]


def test_create_store_without_invitation_keeps_legacy_response_shape():
    create_store_usecase = FakeCreateStoreUsecase()
    issue_usecase = FakeCreateStoreInvitationUsecase()
    client = build_client(issue_usecase, create_store_usecase=create_store_usecase)

    response = client.post(
        "/api/v1/dashboard/stores",
        json={
            "name": "신규 매장",
            "store_type": "CAFE",
        },
    )

    assert response.status_code == 201
    assert response.json()["data"] == {
        "id": str(STORE_ID),
        "name": "신규 매장",
    }
    assert create_store_usecase.calls[0]["name"] == "신규 매장"
    assert issue_usecase.calls == []


def test_issue_invitation_non_uuid_store_id_returns_422():
    usecase = FakeCreateStoreInvitationUsecase()
    client = build_client(usecase)

    response = client.post("/api/v1/dashboard/stores/store-1/invitations")

    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert usecase.calls == []


def test_issue_invitation_not_connectable_store_returns_409():
    usecase = FakeCreateStoreInvitationUsecase(error=AppException(MemberErrorCode.STORE_NOT_CONNECTABLE))
    client = build_client(usecase)

    response = client.post(f"/api/v1/dashboard/stores/{STORE_ID}/invitations")

    assert response.status_code == 409
    assert response.json()["code"] == "STORE_NOT_CONNECTABLE"


def test_issue_invitation_rate_limited_returns_429():
    usecase = FakeCreateStoreInvitationUsecase(error=AppException(MemberErrorCode.INVITATION_RATE_LIMITED))
    client = build_client(usecase)

    response = client.post(f"/api/v1/dashboard/stores/{STORE_ID}/invitations")

    assert response.status_code == 429
    assert response.json()["code"] == "INVITATION_RATE_LIMITED"


def test_delete_invitation_revokes_active_owner_key():
    issue_usecase = FakeCreateStoreInvitationUsecase()
    revoke_usecase = FakeRevokeStoreInvitationUsecase(
        result=StoreInvitationRevoked(
            store_id=STORE_ID,
            invite_role="owner",
            revoked_count=1,
        )
    )
    client = build_client(issue_usecase, revoke_usecase)

    response = client.delete(f"/api/v1/dashboard/stores/{STORE_ID}/invitations")

    assert response.status_code == 200
    assert response.json() == {
        "status": 200,
        "data": {
            "store_id": str(STORE_ID),
            "invite_role": "owner",
            "revoked_count": 1,
        },
        "message": None,
    }
    assert revoke_usecase.calls == [STORE_ID]


def test_delete_invitation_unknown_store_returns_404():
    issue_usecase = FakeCreateStoreInvitationUsecase()
    revoke_usecase = FakeRevokeStoreInvitationUsecase(error=AppException(StoreErrorCode.STORE_NOT_FOUND))
    client = build_client(issue_usecase, revoke_usecase)

    response = client.delete(f"/api/v1/dashboard/stores/{STORE_ID}/invitations")

    assert response.status_code == 404
    assert response.json()["code"] == "STORE_NOT_FOUND"
