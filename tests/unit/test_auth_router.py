from types import SimpleNamespace
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.application.auth.result.session_result import SessionIssuedResult, StoreJoinRequiredResult
from app.common.dependencies import (
    resolve_mobile_session_usecase,
    get_dev_auth_token_usecase,
    get_join_store_usecase,
    get_logout_usecase,
    get_refresh_token_usecase,
    get_required_api_key_verifier,
    get_social_login_usecase,
)
from app.common.error import AppException, AuthErrorCode
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.auth_router import auth_router
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.auth import MobileSession


MEMBER_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a67")
STORE_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a68")


class FakeSocialLoginUsecase:
    def __init__(self):
        self.calls = []

    def execute(
        self,
        provider,
        credential_type,
        credential,
        raw_nonce=None,
        provider_client_id=None,
    ):
        self.calls.append(
            SimpleNamespace(
                provider=provider,
                credential_type=credential_type,
                credential=credential,
                raw_nonce=raw_nonce,
                provider_client_id=provider_client_id,
            )
        )
        return StoreJoinRequiredResult(member_id=MEMBER_ID, join_store_token="join-token")


class FailingSocialLoginUsecase:
    def __init__(self, error_code):
        self.error_code = error_code
        self.calls = []

    def execute(
        self,
        provider,
        credential_type,
        credential,
        raw_nonce=None,
        provider_client_id=None,
    ):
        self.calls.append(
            SimpleNamespace(
                provider=provider,
                credential_type=credential_type,
                credential=credential,
                raw_nonce=raw_nonce,
                provider_client_id=provider_client_id,
            )
        )
        raise AppException(self.error_code)


class FakeJoinStoreUsecase:
    def __init__(self):
        self.calls = []

    def execute(self, join_store_token, invite_code):
        self.calls.append(SimpleNamespace(join_store_token=join_store_token, invite_code=invite_code))
        return SessionIssuedResult(
            member_id=MEMBER_ID,
            store_id=STORE_ID,
            store_role="owner",
            membership_status="active",
            access_token="access-token",
            refresh_token="refresh-token",
        )


class FakeRefreshTokenUsecase:
    def __init__(self):
        self.calls = []

    def execute(self, refresh_token):
        self.calls.append(refresh_token)
        return {"access_token": "new-access-token", "refresh_token": "new-refresh-token"}


class FakeLogoutUsecase:
    def __init__(self):
        self.calls = []

    def execute(self, refresh_token):
        self.calls.append(refresh_token)
        return {"logged_out": True}


class FakeCurrentSessionUsecase:
    def __init__(self):
        self.calls = []

    def execute(self, access_token):
        self.calls.append(access_token)
        # 실제 ResolveMobileSessionUsecase 와 동일하게 MobileSession 을 반환한다 —
        # /me 라우터가 .auth_me_data 로 화면 페이로드를 꺼내 쓴다.
        return MobileSession(
            member_id="member-1",
            store_id="store-1",
            store_role="owner",
            auth_me_data={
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
        )


class FakeDevAuthTokenUsecase:
    def __init__(self):
        self.calls = []

    def execute(self, member_id=None, store_id=None):
        self.calls.append(SimpleNamespace(member_id=member_id, store_id=store_id))
        return SessionIssuedResult(
            member_id=MEMBER_ID,
            store_id=STORE_ID,
            store_role="owner",
            membership_status="active",
            access_token="dev-access-token",
            refresh_token="dev-refresh-token",
        )


def build_client(
    social_login_usecase=None,
    join_store_usecase=None,
    refresh_token_usecase=None,
    logout_usecase=None,
    current_session_usecase=None,
    dev_auth_token_usecase=None,
) -> TestClient:
    app = FastAPI()
    register_error_handlers(app)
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
        app.dependency_overrides[resolve_mobile_session_usecase] = lambda: current_session_usecase
    if dev_auth_token_usecase is not None:
        app.dependency_overrides[get_dev_auth_token_usecase] = lambda: dev_auth_token_usecase
        app.dependency_overrides[get_required_api_key_verifier] = lambda: None
    return TestClient(app)


def test_social_login_returns_success_envelope():
    usecase = FakeSocialLoginUsecase()
    client = build_client(social_login_usecase=usecase)

    response = client.post(
        "/api/v1/auth/social-login",
        json={
            "provider": "kakao",
            "credential_type": "access_token",
            "credential": "provider-token",
            "provider_client_id": "kakao-native-client",
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": 200,
        "data": {
            "member_id": str(MEMBER_ID),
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
    assert usecase.calls[0].credential_type == "access_token"
    assert usecase.calls[0].credential == "provider-token"
    assert usecase.calls[0].raw_nonce is None
    assert usecase.calls[0].provider_client_id == "kakao-native-client"


def test_social_login_rejects_legacy_provider_token_contract():
    usecase = FakeSocialLoginUsecase()
    client = build_client(social_login_usecase=usecase)

    response = client.post(
        "/api/v1/auth/social-login",
        json={"provider": "kakao", "provider_token": "provider-token"},
    )

    assert response.status_code == 422
    assert usecase.calls == []


def test_social_login_provider_credential_failure_returns_canonical_error_code():
    usecase = FailingSocialLoginUsecase(AuthErrorCode.PROVIDER_CREDENTIAL_INVALID)
    client = build_client(social_login_usecase=usecase)

    response = client.post(
        "/api/v1/auth/social-login",
        json={
            "provider": "google",
            "credential_type": "id_token",
            "credential": "provider-id-token",
            "raw_nonce": None,
        },
    )

    assert response.status_code == 401
    body = response.json()
    assert body["code"] == "PROVIDER_CREDENTIAL_INVALID"
    assert body["path"] == "/api/v1/auth/social-login"
    assert "provider-id-token" not in str(body)
    assert usecase.calls[0].provider == "google"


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


def test_dev_auth_token_returns_success_envelope_and_requires_dependency_gate():
    usecase = FakeDevAuthTokenUsecase()
    client = build_client(dev_auth_token_usecase=usecase)

    response = client.post(
        "/api/v1/auth/dev-token",
        json={
            "member_id": "018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
            "store_id": "018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": 200,
        "data": {
            "member_id": str(MEMBER_ID),
            "store_id": str(STORE_ID),
            "store_role": "owner",
            "membership_status": "active",
            "access_token": "dev-access-token",
            "refresh_token": "dev-refresh-token",
        },
        "message": None,
    }
    assert str(usecase.calls[0].member_id) == "018ff6f2-7b4a-7000-8d84-54c93f5b8a67"
    assert str(usecase.calls[0].store_id) == "018ff6f2-7b4a-7000-8d84-54c93f5b8a68"


def test_dev_auth_token_accepts_empty_request_body_for_default_dev_membership():
    usecase = FakeDevAuthTokenUsecase()
    client = build_client(dev_auth_token_usecase=usecase)

    response = client.post("/api/v1/auth/dev-token", json={})

    assert response.status_code == 200
    assert usecase.calls[0].member_id is None
    assert usecase.calls[0].store_id is None


def test_auth_routes_declare_response_models_for_openapi():
    response_models = {route.path: route.response_model for route in auth_router.routes}

    assert response_models["/auth/social-login"] is not None
    assert response_models["/auth/dev-token"] is not None
    assert response_models["/auth/join-store"] is not None
    assert response_models["/auth/refresh"] is not None
    assert response_models["/auth/logout"] is not None
    assert response_models["/auth/me"] is not None
