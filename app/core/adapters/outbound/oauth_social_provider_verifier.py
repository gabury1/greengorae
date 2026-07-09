from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

import httpx
import jwt

from app.common.config import Settings
from app.common.error import AppException, AuthErrorCode
from app.core.ports.social_auth import SocialAccount, SocialCredential


GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")
APPLE_TOKEN_URL = "https://appleid.apple.com/auth/token"
APPLE_JWKS_URL = "https://appleid.apple.com/auth/keys"
APPLE_ISSUER = "https://appleid.apple.com"
KAKAO_TOKEN_INFO_URL = "https://kapi.kakao.com/v1/user/access_token_info"
KAKAO_USERINFO_URL = "https://kapi.kakao.com/v2/user/me"
ID_TOKEN_LEEWAY_SECONDS = 60


class OAuthSocialProviderVerifier:
    def __init__(
        self,
        *,
        settings: Settings,
        http_client: Any | None = None,
        jwt_decode: Callable[..., dict[str, Any]] = jwt.decode,
        jwt_encode: Callable[..., str] = jwt.encode,
        jwks_client_factory: Callable[[str], Any] = jwt.PyJWKClient,
    ):
        self.settings = settings
        self.http_client = http_client or httpx.Client(timeout=5.0)
        self.jwt_decode = jwt_decode
        self.jwt_encode = jwt_encode
        self.jwks_client_factory = jwks_client_factory

    def verify(self, credential: SocialCredential) -> SocialAccount:
        self._validate_credential_shape(credential)
        if credential.provider == "google":
            self._require_settings(self.settings.google_oauth_client_id)
            return self._verify_google(credential)
        if credential.provider == "apple":
            apple_client_ids = self._apple_client_ids(credential.provider_client_id)
            self._require_settings(
                self.settings.apple_team_id,
                self.settings.apple_key_id,
                self._apple_private_key(),
                apple_client_ids[0] if apple_client_ids else "",
            )
            return self._verify_apple(credential, apple_client_ids)
        if credential.provider == "kakao":
            self._require_settings(self.settings.kakao_app_id)
            return self._verify_kakao(credential)
        raise AppException(AuthErrorCode.AUTH_PROVIDER_UNSUPPORTED)

    def _validate_credential_shape(self, credential: SocialCredential) -> None:
        if not credential.credential.strip():
            raise AppException(AuthErrorCode.PROVIDER_CREDENTIAL_INVALID)
        if credential.provider == "google" and credential.credential_type != "id_token":
            raise AppException(AuthErrorCode.PROVIDER_CREDENTIAL_INVALID)
        if credential.provider == "apple":
            if credential.credential_type != "authorization_code" or not credential.raw_nonce:
                raise AppException(AuthErrorCode.PROVIDER_CREDENTIAL_INVALID)
        if credential.provider == "kakao" and credential.credential_type != "access_token":
            raise AppException(AuthErrorCode.PROVIDER_CREDENTIAL_INVALID)

    def _require_settings(self, *values: str | None) -> None:
        if any(value is None or not value.strip() for value in values):
            raise AppException(AuthErrorCode.AUTH_CONFIG_NOT_READY)

    def _verify_google(self, credential: SocialCredential) -> SocialAccount:
        try:
            claims = self._decode_id_token(
                credential.credential,
                jwks_url=GOOGLE_JWKS_URL,
                audience=self.settings.google_oauth_client_id,
                issuer=GOOGLE_ISSUERS,
                algorithms=["RS256"],
            )
            subject = claims.get("sub")
            if not subject:
                raise ValueError("missing sub")
            return SocialAccount(
                provider="google",
                oauth_subject=str(subject),
                email=claims.get("email"),
                display_name=claims.get("name"),
                email_verified=self._truthy(claims.get("email_verified")),
            )
        except AppException:
            raise
        except Exception as exc:
            raise AppException(AuthErrorCode.PROVIDER_CREDENTIAL_INVALID) from exc

    def _verify_apple(
        self,
        credential: SocialCredential,
        client_ids: list[str],
    ) -> SocialAccount:
        last_error: Exception | None = None
        for client_id in client_ids:
            try:
                return self._verify_apple_with_client_id(credential, client_id)
            except AppException as exc:
                last_error = exc
                if credential.provider_client_id:
                    break
            except Exception as exc:
                last_error = exc
                if credential.provider_client_id:
                    break
        raise AppException(AuthErrorCode.PROVIDER_CREDENTIAL_INVALID) from last_error

    def _verify_apple_with_client_id(
        self,
        credential: SocialCredential,
        client_id: str,
    ) -> SocialAccount:
        try:
            client_secret = self._build_apple_client_secret(client_id)
            response = self.http_client.post(
                APPLE_TOKEN_URL,
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "code": credential.credential,
                    "grant_type": "authorization_code",
                },
            )
            response.raise_for_status()
            id_token = response.json().get("id_token")
            if not id_token:
                raise ValueError("missing id_token")
            claims = self._decode_id_token(
                id_token,
                jwks_url=APPLE_JWKS_URL,
                audience=client_id,
                issuer=APPLE_ISSUER,
                algorithms=["RS256"],
            )
            subject = claims.get("sub")
            nonce = claims.get("nonce")
            expected_nonce = hashlib.sha256((credential.raw_nonce or "").encode()).hexdigest()
            if not subject or nonce != expected_nonce:
                raise ValueError("invalid apple claims")
            return SocialAccount(
                provider="apple",
                oauth_subject=str(subject),
                email=claims.get("email"),
                display_name=None,
                email_verified=self._truthy(claims.get("email_verified")),
            )
        except AppException:
            raise
        except Exception as exc:
            raise AppException(AuthErrorCode.PROVIDER_CREDENTIAL_INVALID) from exc

    def _verify_kakao(self, credential: SocialCredential) -> SocialAccount:
        try:
            headers = {"Authorization": f"Bearer {credential.credential}"}
            token_info_response = self.http_client.get(KAKAO_TOKEN_INFO_URL, headers=headers)
            token_info_response.raise_for_status()
            token_info = token_info_response.json()
            subject = token_info.get("id")
            if subject is None:
                raise ValueError("missing kakao id")
            app_id = token_info.get("app_id")
            if app_id is None or str(app_id) != self.settings.kakao_app_id:
                raise ValueError("kakao app mismatch")

            user_response = self.http_client.get(KAKAO_USERINFO_URL, headers=headers)
            user_response.raise_for_status()
            user = user_response.json()
            user_id = user.get("id")
            if user_id is not None and str(user_id) != str(subject):
                raise ValueError("kakao user mismatch")
            kakao_account = user.get("kakao_account") or {}
            profile = kakao_account.get("profile") or {}
            return SocialAccount(
                provider="kakao",
                oauth_subject=str(subject),
                email=kakao_account.get("email"),
                display_name=profile.get("nickname"),
                email_verified=self._truthy(kakao_account.get("is_email_verified")),
            )
        except AppException:
            raise
        except Exception as exc:
            raise AppException(AuthErrorCode.PROVIDER_CREDENTIAL_INVALID) from exc

    def _decode_id_token(
        self,
        id_token: str,
        *,
        jwks_url: str,
        audience: str,
        issuer: str | tuple[str, ...],
        algorithms: list[str],
    ) -> dict[str, Any]:
        signing_key = self.jwks_client_factory(jwks_url).get_signing_key_from_jwt(id_token)
        return self.jwt_decode(
            id_token,
            signing_key.key,
            algorithms=algorithms,
            audience=audience,
            issuer=issuer,
            leeway=ID_TOKEN_LEEWAY_SECONDS,
        )

    @staticmethod
    def _truthy(value: Any) -> bool:
        return value is True or (isinstance(value, str) and value.lower() == "true")

    def _build_apple_client_secret(self, client_id: str) -> str:
        now = datetime.now(UTC)
        payload = {
            "iss": self.settings.apple_team_id,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(days=180)).timestamp()),
            "aud": APPLE_ISSUER,
            "sub": client_id,
        }
        return self.jwt_encode(
            payload,
            self._apple_private_key(),
            algorithm="ES256",
            headers={"kid": self.settings.apple_key_id},
        )

    def _apple_client_ids(self, requested_client_id: str | None = None) -> list[str]:
        configured = self._unique_non_empty(
            [
                self.settings.apple_ios_client_id,
                self.settings.apple_client_id,
            ]
        )
        requested = (requested_client_id or "").strip()
        if not requested:
            raise AppException(AuthErrorCode.PROVIDER_CREDENTIAL_INVALID)
        if not configured:
            return [requested]
        if requested not in configured:
            raise AppException(AuthErrorCode.PROVIDER_CREDENTIAL_INVALID)
        return [requested]

    def _unique_non_empty(self, values: list[str]) -> list[str]:
        result = []
        for value in values:
            trimmed = value.strip()
            if trimmed and trimmed not in result:
                result.append(trimmed)
        return result

    def _apple_private_key(self) -> str:
        if self.settings.apple_private_key.strip():
            return self.settings.apple_private_key
        if self.settings.apple_private_key_path.strip():
            try:
                return Path(self.settings.apple_private_key_path).read_text()
            except OSError:
                return ""
        return ""
