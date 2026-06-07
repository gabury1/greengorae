import base64
import json
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.common.error import AppException, DashboardErrorCode
from app.core.ports.dashboard_auth import DashboardTokenClaims


class SupabaseDashboardTokenVerifier:
    def __init__(
        self,
        project_url: str,
        anon_key: str,
        jwt_issuer: str = "",
        jwt_audience: str = "authenticated",
    ):
        self.project_url = project_url.rstrip("/")
        self.anon_key = anon_key
        self.jwt_issuer = jwt_issuer.rstrip("/") if jwt_issuer else ""
        self.jwt_audience = jwt_audience

    def verify(self, access_token: str) -> DashboardTokenClaims:
        if not self.project_url or not self.anon_key:
            raise AppException(DashboardErrorCode.DASHBOARD_AUTH_NOT_CONFIGURED)

        self._verify_registered_claims(access_token)

        request = Request(
            f"{self.project_url}/auth/v1/user",
            headers={
                "Authorization": f"Bearer {access_token}",
                "apikey": self.anon_key,
            },
            method="GET",
        )

        try:
            with urlopen(request, timeout=5) as response:
                data = json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError):
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED)

        oauth_subject = data.get("id")
        email = data.get("email")
        if not oauth_subject or not email:
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED)

        user_metadata = data.get("user_metadata") or {}
        app_metadata = data.get("app_metadata") or {}
        email_verified = bool(
            data.get("email_confirmed_at")
            or data.get("confirmed_at")
            or user_metadata.get("email_verified")
            or app_metadata.get("email_verified")
        )

        return DashboardTokenClaims(
            oauth_subject=oauth_subject,
            email=email,
            email_verified=email_verified,
        )

    def _verify_registered_claims(self, access_token: str) -> None:
        payload = self._decode_unverified_payload(access_token)
        expected_issuer = self.jwt_issuer or f"{self.project_url}/auth/v1"
        if payload.get("iss", "").rstrip("/") != expected_issuer:
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED)

        audience = payload.get("aud")
        if self.jwt_audience:
            if isinstance(audience, list):
                audience_ok = self.jwt_audience in audience
            else:
                audience_ok = audience == self.jwt_audience
            if not audience_ok:
                raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED)

        exp = payload.get("exp")
        if not isinstance(exp, int | float) or exp <= time.time():
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED)

    @staticmethod
    def _decode_unverified_payload(access_token: str) -> dict:
        parts = access_token.split(".")
        if len(parts) != 3:
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED)
        payload = parts[1]
        padded = payload + "=" * (-len(payload) % 4)
        try:
            return json.loads(base64.urlsafe_b64decode(padded.encode("utf-8")))
        except (ValueError, json.JSONDecodeError):
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED)
