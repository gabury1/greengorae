import base64
import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from app.common.error import AppException, AuthErrorCode
from app.core.adapters.outbound.auth.jwt_auth_token_service import JwtAuthTokenService
from app.core.ports.external.auth_token import (
    AccessTokenClaims,
    JoinStoreTokenClaims,
    RefreshTokenClaims,
)


def _payload(token: str) -> dict:
    payload_segment = token.split(".")[1]
    padded = payload_segment + "=" * (-len(payload_segment) % 4)
    return json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _jwt(payload: dict, secret: str) -> str:
    header = {"alg": "HS256", "typ": "JWT"}
    signing_input = ".".join(
        [
            _b64url(json.dumps(header, separators=(",", ":")).encode("utf-8")),
            _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8")),
        ]
    )
    signature = hmac.new(
        secret.encode("utf-8"),
        signing_input.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return f"{signing_input}.{_b64url(signature)}"


def test_jwt_service_issues_and_verifies_access_token_claims():
    service = JwtAuthTokenService(secret_key="test-secret")
    member_id = uuid4()
    store_id = uuid4()
    expires_at = datetime(2030, 6, 7, 12, 15, tzinfo=UTC)

    token = service.issue_access_token(
        AccessTokenClaims(
            member_id=member_id,
            store_id=store_id,
            store_role="owner",
            expires_at=expires_at,
        )
    )

    assert _payload(token) == {
        "token_type": "access",
        "sub": str(member_id),
        "store_id": str(store_id),
        "store_role": "owner",
        "exp": int(expires_at.timestamp()),
    }
    assert service.verify_access_token(token) == AccessTokenClaims(
        member_id=member_id,
        store_id=store_id,
        store_role="owner",
        expires_at=expires_at,
    )


def test_jwt_service_issues_and_verifies_refresh_and_join_store_token_claims():
    service = JwtAuthTokenService(secret_key="test-secret")
    member_id = uuid4()
    token_id = uuid4()
    refresh_expires_at = datetime(2030, 8, 6, 12, 0, tzinfo=UTC)
    join_expires_at = datetime(2030, 6, 7, 12, 10, tzinfo=UTC)

    refresh_token = service.issue_refresh_token(
        RefreshTokenClaims(
            token_id=token_id,
            member_id=member_id,
            expires_at=refresh_expires_at,
        )
    )
    join_store_token = service.issue_join_store_token(
        JoinStoreTokenClaims(
            member_id=member_id,
            expires_at=join_expires_at,
        )
    )

    assert _payload(refresh_token) == {
        "token_type": "refresh",
        "jti": str(token_id),
        "sub": str(member_id),
        "exp": int(refresh_expires_at.timestamp()),
    }
    assert _payload(join_store_token) == {
        "token_type": "join_store",
        "sub": str(member_id),
        "exp": int(join_expires_at.timestamp()),
    }
    assert service.verify_refresh_token(refresh_token) == RefreshTokenClaims(
        token_id=token_id,
        member_id=member_id,
        expires_at=refresh_expires_at,
    )
    assert service.verify_join_store_token(join_store_token) == JoinStoreTokenClaims(
        member_id=member_id,
        expires_at=join_expires_at,
    )


@pytest.mark.parametrize(
    ("verify_method", "claims"),
    [
        (
            "verify_access_token",
            RefreshTokenClaims(
                token_id=UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a67"),
                member_id=UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a68"),
                expires_at=datetime(2030, 8, 6, 12, 0, tzinfo=UTC),
            ),
        ),
        (
            "verify_refresh_token",
            JoinStoreTokenClaims(
                member_id=UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a68"),
                expires_at=datetime(2030, 6, 7, 12, 10, tzinfo=UTC),
            ),
        ),
        (
            "verify_join_store_token",
            AccessTokenClaims(
                member_id=UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a68"),
                store_id=UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a69"),
                store_role="staff",
                expires_at=datetime(2030, 6, 7, 12, 15, tzinfo=UTC),
            ),
        ),
    ],
)
def test_jwt_service_rejects_wrong_token_type(verify_method, claims):
    service = JwtAuthTokenService(secret_key="test-secret")
    token = (
        service.issue_refresh_token(claims)
        if isinstance(claims, RefreshTokenClaims)
        else service.issue_join_store_token(claims)
        if isinstance(claims, JoinStoreTokenClaims)
        else service.issue_access_token(claims)
    )

    with pytest.raises(AppException) as exc_info:
        getattr(service, verify_method)(token)

    assert exc_info.value.error_code == AuthErrorCode.AUTH_TOKEN_INVALID


@pytest.mark.parametrize(
    "token",
    [
        "not-a-jwt",
        "abc.def.ghi",
        "",
    ],
)
def test_jwt_service_rejects_malformed_tokens(token):
    service = JwtAuthTokenService(secret_key="test-secret")

    with pytest.raises(AppException) as exc_info:
        service.verify_access_token(token)

    assert exc_info.value.error_code == AuthErrorCode.AUTH_TOKEN_INVALID


def test_jwt_service_rejects_tokens_with_invalid_signature():
    issuer = JwtAuthTokenService(secret_key="issuer-secret")
    verifier = JwtAuthTokenService(secret_key="verifier-secret")
    token = issuer.issue_join_store_token(
        JoinStoreTokenClaims(
            member_id=uuid4(),
            expires_at=datetime(2030, 6, 7, 12, 10, tzinfo=UTC),
        )
    )

    with pytest.raises(AppException) as exc_info:
        verifier.verify_join_store_token(token)

    assert exc_info.value.error_code == AuthErrorCode.AUTH_TOKEN_INVALID


def test_jwt_service_rejects_missing_required_claims():
    service = JwtAuthTokenService(secret_key="test-secret")
    token = _jwt(
        {
            "token_type": "access",
            "sub": str(uuid4()),
            "exp": int(datetime(2030, 6, 7, 12, 15, tzinfo=UTC).timestamp()),
        },
        "test-secret",
    )

    with pytest.raises(AppException) as exc_info:
        service.verify_access_token(token)

    assert exc_info.value.error_code == AuthErrorCode.AUTH_TOKEN_INVALID


def test_jwt_service_rejects_expired_tokens():
    service = JwtAuthTokenService(secret_key="test-secret")
    token = service.issue_access_token(
        AccessTokenClaims(
            member_id=uuid4(),
            store_id=uuid4(),
            store_role="viewer",
            expires_at=datetime.now(UTC) - timedelta(seconds=1),
        )
    )

    with pytest.raises(AppException) as exc_info:
        service.verify_access_token(token)

    assert exc_info.value.error_code == AuthErrorCode.AUTH_TOKEN_EXPIRED
