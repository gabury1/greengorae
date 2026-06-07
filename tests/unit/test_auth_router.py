from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import (
    get_current_session_usecase,
    get_join_store_usecase,
    get_logout_usecase,
    get_refresh_token_usecase,
    get_social_login_usecase,
)
from app.core.adapters.inbound.auth_router import auth_router
from app.core.adapters.inbound.api_v1_router import api_v1_router


class FakeSocialLoginUsecase:
    def __init__(self):
        self.calls = []

    def execute(self, request):
        self.calls.append(request)
        return {
            "member_id": "member-1",
            "store_id": None,
            "store_role": None,
            "membership_status": "none",
            "requires_store_invite": True,
            "join_store_token": "join-token",
            "access_token": None,
            "refresh_token": None,
        }


class FakeJoinStoreUsecase:
    def __init__(self):
        self.calls = []

    def execute(self, request):
        self.calls.append(request)
        return {
            "member_id": "member-1",
            "store_id": "store-1",
            "store_role": "owner",
            "membership_status": "active",
            "access_token": "access-token",
            "refresh_token": "refresh-token",
        }


class FakeRefreshTokenUsecase:
    def __init__(self):
        self.calls = []

    def execute(self, request):
        self.calls.append(request)
        return {"access_token": "new-access-token", "refresh_token": "new-refresh-token"}


class FakeLogoutUsecase:
    def __init__(self):
        self.calls = []

    def execute(self, request):
        self.calls.append(request)
        return {"logged_out": True}


class FakeCurrentSessionUsecase:
    def __init__(self):
        self.calls = []

    def execute(self, access_token):
        self.calls.append(access_token)
        return {
            "member": {
                "id": "member-1",
                "email": "user@example.com",
                "display_name": "홍길동",
                "provider": "kakao",
            },
            "store": {
                "id": "store-1",
                "name": "A PC방",
                "address": "서울시 ...",
            },
            "membership": {
                "role": "owner",
                "status": "active",
            },
        }


def build_client(
    social_login_usecase=None,
    join_store_usecase=None,
    refresh_token_usecase=None,
    logout_usecase=None,
    current_session_usecase=None,
) -> TestClient:
    app = FastAPI()
    app.include_router(api_v1_router)
    if social_login_usecase is not None:
        app.dependency_overrides[get_social_login_usecase] = lambda: social_login_usecase
    if join_store_usecase is not None:
        app.dependency_overrides[get_join_store_usecase] = lambda: join_store_usecase
    if refresh_token_usecase is not None:
        app.dependency_overrides[get_refresh_token_usecase] = lambda: refresh_token_usecase
    if logout_usecase is not None:
        app.dependency_overrides[get_logout_usecase] = lambda: logout_usecase
    if current_session_usecase is not None:
        app.dependency_overrides[get_current_session_usecase] = lambda: current_session_usecase
    return TestClient(app)


def test_social_login_returns_success_envelope():
    usecase = FakeSocialLoginUsecase()
    client = build_client(social_login_usecase=usecase)

    response = client.post(
        "/api/v1/auth/social-login",
        json={"provider": "kakao", "provider_token": "provider-token"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": 200,
        "data": {
            "member_id": "member-1",
            "store_id": None,
            "store_role": None,
            "membership_status": "none",
            "requires_store_invite": True,
            "join_store_token": "join-token",
            "access_token": None,
            "refresh_token": None,
        },
        "message": None,
    }
    assert usecase.calls[0].provider == "kakao"


def test_auth_me_dependency_extracts_bearer_token_and_returns_store_address():
    usecase = FakeCurrentSessionUsecase()
    client = build_client(current_session_usecase=usecase)

    response = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer access-token"})

    assert response.status_code == 200
    assert response.json() == {
        "status": 200,
        "data": {
            "member": {
                "id": "member-1",
                "email": "user@example.com",
                "display_name": "홍길동",
                "provider": "kakao",
            },
            "store": {
                "id": "store-1",
                "name": "A PC방",
                "address": "서울시 ...",
            },
            "membership": {
                "role": "owner",
                "status": "active",
            },
        },
        "message": None,
    }
    assert usecase.calls == ["access-token"]


def test_join_store_refresh_and_logout_return_success_envelopes():
    join_store_usecase = FakeJoinStoreUsecase()
    refresh_token_usecase = FakeRefreshTokenUsecase()
    logout_usecase = FakeLogoutUsecase()
    client = build_client(
        join_store_usecase=join_store_usecase,
        refresh_token_usecase=refresh_token_usecase,
        logout_usecase=logout_usecase,
    )

    join_response = client.post(
        "/api/v1/auth/join-store",
        json={"join_store_token": "join-token", "invite_code": "ABCD1234"},
    )
    refresh_response = client.post("/api/v1/auth/refresh", json={"refresh_token": "refresh-token"})
    logout_response = client.post("/api/v1/auth/logout", json={"refresh_token": "refresh-token"})

    assert join_response.json()["status"] == 200
    assert join_response.json()["data"]["store_role"] == "owner"
    assert refresh_response.json() == {
        "status": 200,
        "data": {"access_token": "new-access-token", "refresh_token": "new-refresh-token"},
        "message": None,
    }
    assert logout_response.json() == {
        "status": 200,
        "data": {"logged_out": True},
        "message": None,
    }


def test_auth_routes_declare_response_models_for_openapi():
    response_models = {route.path: route.response_model for route in auth_router.routes}

    assert response_models["/auth/social-login"] is not None
    assert response_models["/auth/join-store"] is not None
    assert response_models["/auth/refresh"] is not None
    assert response_models["/auth/logout"] is not None
    assert response_models["/auth/me"] is not None
