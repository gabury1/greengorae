from __future__ import annotations

import time
from typing import Any

import httpx
import jwt

from app.common.config import Settings
from app.common.error import AppException, DashboardErrorCode
from app.core.ports.dashboard_auth import DashboardTokenClaims, DashboardTokenVerifier


class SupabaseDashboardTokenVerifier(DashboardTokenVerifier):
    def __init__(
        self,
        *,
        settings: Settings,
        http_client: Any | None = None,
        jwt_decode: Any = jwt.decode,
        clock: Any = time.time,
    ):
        self.settings = settings
        self.http_client = http_client or httpx.Client(timeout=5.0)
        self.jwt_decode = jwt_decode
        self.clock = clock

    def verify(self, access_token: str) -> DashboardTokenClaims:
        project_url = self.settings.supabase_project_url.rstrip("/")
        anon_key = self.settings.supabase_anon_key
        if not project_url or not anon_key:
            raise AppException(DashboardErrorCode.DASHBOARD_AUTH_NOT_CONFIGURED)

        claims = self._decode_and_validate_claims(access_token, project_url)
        user = self._fetch_user(project_url, anon_key, access_token)
        subject = str(user.get("id") or claims.get("sub") or "")
        email = str(user.get("email") or claims.get("email") or "").strip().lower()
        email_verified = bool(
            user.get("email_confirmed_at")
            or user.get("confirmed_at")
            or claims.get("email_verified") is True
        )
        if not subject or not email or not email_verified:
            raise AppException(DashboardErrorCode.DASHBOARD_FORBIDDEN)
        return DashboardTokenClaims(
            oauth_subject=subject,
            email=email,
            email_verified=email_verified,
        )

    def _decode_and_validate_claims(self, access_token: str, project_url: str) -> dict[str, Any]:
        try:
            claims = self.jwt_decode(
                access_token,
                options={
                    "verify_signature": False,
                    "verify_aud": False,
                    "verify_exp": False,
                },
            )
        except Exception as exc:
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED) from exc

        issuer = str(claims.get("iss") or "")
        expected_issuer = (
            self.settings.supabase_jwt_issuer.strip()
            or f"{project_url}/auth/v1"
        )
        if issuer != expected_issuer:
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED)

        audience = claims.get("aud")
        expected_audience = self.settings.supabase_jwt_audience
        if isinstance(audience, list):
            audience_ok = expected_audience in audience
        else:
            audience_ok = audience == expected_audience
        if not audience_ok:
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED)

        expires_at = claims.get("exp")
        if not isinstance(expires_at, int | float) or expires_at <= self.clock():
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED)
        return claims

    def _fetch_user(self, project_url: str, anon_key: str, access_token: str) -> dict[str, Any]:
        try:
            response = self.http_client.get(
                f"{project_url}/auth/v1/user",
                headers={
                    "apikey": anon_key,
                    "Authorization": f"Bearer {access_token}",
                },
            )
            response.raise_for_status()
            user = response.json()
        except httpx.HTTPStatusError as exc:
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED) from exc
        except Exception as exc:
            raise AppException(DashboardErrorCode.DASHBOARD_AUTH_NOT_CONFIGURED) from exc
        if not isinstance(user, dict):
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED)
        return user
