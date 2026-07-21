from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.common.config import Settings
from app.common.error import AppException, DashboardErrorCode
from app.core.adapters.outbound.auth.supabase_dashboard_token_verifier import (
    SupabaseDashboardTokenVerifier,
)


class FakeResponse:
    def __init__(self, body: dict[str, Any], status_code: int = 200):
        self._body = body
        self.status_code = status_code
        self.request = httpx.Request("GET", "https://example.supabase.co/auth/v1/user")

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                "bad token",
                request=self.request,
                response=httpx.Response(self.status_code),
            )

    def json(self):
        return self._body


class FakeHttpClient:
    def __init__(self, response: FakeResponse):
        self.response = response
        self.calls = []

    def get(self, url: str, *, headers: dict[str, str]):
        self.calls.append((url, headers))
        return self.response


def settings(**overrides):
    return Settings(
        supabase_project_url="https://example.supabase.co",
        supabase_anon_key="anon-key",
        _env_file=None,
        **overrides,
    )


def jwt_decode(_token, **_kwargs):
    return {
        "iss": "https://example.supabase.co/auth/v1",
        "aud": "authenticated",
        "exp": 2_000,
        "sub": "supabase-subject",
        "email": "admin@example.com",
    }


def test_supabase_dashboard_token_verifier_returns_verified_claims():
    http_client = FakeHttpClient(
        FakeResponse(
            {
                "id": "supabase-subject",
                "email": "Admin@Example.com",
                "email_confirmed_at": "2026-07-09T00:00:00Z",
            }
        )
    )
    verifier = SupabaseDashboardTokenVerifier(
        settings=settings(),
        http_client=http_client,
        jwt_decode=jwt_decode,
        clock=lambda: 1_000,
    )

    claims = verifier.verify("access-token")

    assert claims.oauth_subject == "supabase-subject"
    assert claims.email == "admin@example.com"
    assert claims.email_verified is True
    assert http_client.calls == [
        (
            "https://example.supabase.co/auth/v1/user",
            {"apikey": "anon-key", "Authorization": "Bearer access-token"},
        )
    ]


def test_supabase_dashboard_token_verifier_rejects_wrong_issuer():
    def wrong_issuer(_token, **_kwargs):
        return {"iss": "https://evil.example/auth/v1", "aud": "authenticated", "exp": 2_000}

    verifier = SupabaseDashboardTokenVerifier(
        settings=settings(),
        http_client=FakeHttpClient(FakeResponse({})),
        jwt_decode=wrong_issuer,
        clock=lambda: 1_000,
    )

    with pytest.raises(AppException) as exc_info:
        verifier.verify("access-token")

    assert exc_info.value.error_code == DashboardErrorCode.DASHBOARD_UNAUTHORIZED


def test_supabase_dashboard_token_verifier_requires_confirmed_email():
    verifier = SupabaseDashboardTokenVerifier(
        settings=settings(),
        http_client=FakeHttpClient(FakeResponse({"id": "sub", "email": "admin@example.com"})),
        jwt_decode=jwt_decode,
        clock=lambda: 1_000,
    )

    with pytest.raises(AppException) as exc_info:
        verifier.verify("access-token")

    assert exc_info.value.error_code == DashboardErrorCode.DASHBOARD_FORBIDDEN
