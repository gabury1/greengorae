"""auth_router 6개 엔드포인트의 wire 스냅샷.

auth 유스케이스들은 전부 **plain dict**를 돌려주고 라우터가 그걸 success()로 감싼다.
`response_model=SocialLoginEnvelope` 같은 선언이 붙어 있지만 success()가 JSONResponse를
직접 반환하므로 그 스키마는 런타임에 돌지 않는다 — 그래서 실제 나가는 키 순서는
usecase dict의 삽입 순서다. 여기서 박제하는 게 정확히 그 순서다.
"""

from __future__ import annotations

from app.common.dependencies import (
    resolve_mobile_session_usecase,
    get_dev_auth_token_usecase,
    get_join_store_usecase,
    get_logout_usecase,
    get_refresh_token_usecase,
    get_social_login_usecase,
)
from app.common.error import AppException, AuthErrorCode

from tests.wire.conftest import MEMBER_ID, MOBILE_SESSION, STORE_ID, assert_wire, stub


def test_wire_auth_social_login_requires_store_invite(wire_app, client):
    # 매장 미소속 경로 — store/token 계열이 전부 null로 나가는지(키 생략이 아니라)를 박제.
    stub(
        wire_app,
        get_social_login_usecase,
        {
            "member_id": MEMBER_ID,
            "store_id": None,
            "store_role": None,
            "membership_status": "none",
            "requires_store_invite": True,
            "join_store_token": "join-store-token",
            "access_token": None,
            "refresh_token": None,
        },
    )

    response = client.post(
        "/api/v1/auth/social-login",
        json={"provider": "kakao", "credential_type": "access_token", "credential": "cred"},
    )

    assert_wire("auth_social_login_requires_store_invite", response)


def test_wire_auth_social_login_logged_in(wire_app, client):
    stub(
        wire_app,
        get_social_login_usecase,
        {
            "member_id": MEMBER_ID,
            "store_id": STORE_ID,
            "store_role": "owner",
            "membership_status": "active",
            "requires_store_invite": False,
            "join_store_token": None,
            "access_token": "access-token",
            "refresh_token": "refresh-token",
        },
    )

    response = client.post(
        "/api/v1/auth/social-login",
        json={"provider": "kakao", "credential_type": "access_token", "credential": "cred"},
    )

    assert_wire("auth_social_login_logged_in", response)


def test_wire_auth_dev_token(wire_app, client):
    stub(
        wire_app,
        get_dev_auth_token_usecase,
        {
            "member_id": MEMBER_ID,
            "store_id": STORE_ID,
            "store_role": "owner",
            "membership_status": "active",
            "access_token": "access-token",
            "refresh_token": "refresh-token",
        },
    )

    response = client.post("/api/v1/auth/dev-token", json={})

    assert_wire("auth_dev_token", response)


def test_wire_auth_join_store(wire_app, client):
    stub(
        wire_app,
        get_join_store_usecase,
        {
            "member_id": MEMBER_ID,
            "store_id": STORE_ID,
            "store_role": "owner",
            "membership_status": "active",
            "access_token": "access-token",
            "refresh_token": "refresh-token",
        },
    )

    response = client.post(
        "/api/v1/auth/join-store",
        json={"join_store_token": "join-store-token", "invite_code": "ABCD1234"},
    )

    assert_wire("auth_join_store", response)


def test_wire_auth_refresh(wire_app, client):
    stub(
        wire_app,
        get_refresh_token_usecase,
        {"access_token": "new-access-token", "refresh_token": "new-refresh-token"},
    )

    response = client.post("/api/v1/auth/refresh", json={"refresh_token": "refresh-token"})

    assert_wire("auth_refresh", response)


def test_wire_auth_logout(wire_app, client):
    stub(wire_app, get_logout_usecase, {"logged_out": True})

    response = client.post("/api/v1/auth/logout", json={"refresh_token": "refresh-token"})

    assert_wire("auth_logout", response)


def test_wire_auth_me(wire_app, client):
    # /me는 MobileSession 자체가 아니라 그 안의 auth_me_data(dict)를 응답으로 쓴다.
    stub(wire_app, resolve_mobile_session_usecase, MOBILE_SESSION)

    response = client.get("/api/v1/auth/me")

    assert_wire("auth_me", response)


# ── 에러 응답 ────────────────────────────────────────────────────────────────


def test_wire_auth_me_token_invalid_error(wire_app, client):
    # AppException 경로의 에러 envelope 모양(status/code/error/timestamp/message/path).
    stub(
        wire_app,
        resolve_mobile_session_usecase,
        raises=AppException(AuthErrorCode.AUTH_TOKEN_INVALID),
    )

    response = client.get("/api/v1/auth/me")

    assert_wire("auth_me_token_invalid", response, status_code=401)


def test_wire_auth_social_login_validation_error(wire_app, client):
    # RequestValidationError 경로 — code는 고정 문자열 VALIDATION_ERROR,
    # message는 'body.field: 사유'를 ; 로 이은 요약이다.
    # 유스케이스 provider도 덮어야 한다: FastAPI는 body 검증 실패 여부와 무관하게
    # Depends provider를 먼저 해석하므로, 안 덮으면 컨테이너 부재로 500이 먼저 난다.
    stub(wire_app, get_social_login_usecase, None)

    response = client.post("/api/v1/auth/social-login", json={"provider": "kakao"})

    assert_wire("auth_social_login_validation_error", response, status_code=422)
