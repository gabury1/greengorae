import base64
import hashlib
import hmac
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.common.error import AppException, AuthErrorCode
from app.core.ports.auth_token import (
    AccessTokenClaims,
    JoinStoreTokenClaims,
    RefreshTokenClaims,
)


class JwtAuthTokenService:
    def __init__(self, secret_key: str, algorithm: str = "HS256"):
        if algorithm != "HS256":
            raise AppException(AuthErrorCode.AUTH_CONFIG_NOT_READY)
        if not secret_key:
            raise AppException(AuthErrorCode.AUTH_CONFIG_NOT_READY)
        self._secret_key = secret_key
        self._algorithm = algorithm

    def issue_access_token(self, claims: AccessTokenClaims) -> str:
        return self._encode(
            {
                "token_type": "access",
                "sub": str(claims.member_id),
                "store_id": str(claims.store_id),
                "store_role": claims.store_role,
                "exp": int(claims.expires_at.timestamp()),
            }
        )

    def issue_refresh_token(self, claims: RefreshTokenClaims) -> str:
        return self._encode(
            {
                "token_type": "refresh",
                "jti": str(claims.token_id),
                "sub": str(claims.member_id),
                "exp": int(claims.expires_at.timestamp()),
            }
        )

    def issue_join_store_token(self, claims: JoinStoreTokenClaims) -> str:
        return self._encode(
            {
                "token_type": "join_store",
                "sub": str(claims.member_id),
                "exp": int(claims.expires_at.timestamp()),
            }
        )

    def verify_access_token(self, token: str) -> AccessTokenClaims:
        payload = self._decode(token, expected_token_type="access")
        try:
            return AccessTokenClaims(
                member_id=UUID(payload["sub"]),
                store_id=UUID(payload["store_id"]),
                store_role=payload["store_role"],
                expires_at=self._expires_at(payload["exp"]),
            )
        except (KeyError, TypeError, ValueError):
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID) from None

    def verify_refresh_token(self, token: str) -> RefreshTokenClaims:
        payload = self._decode(token, expected_token_type="refresh")
        try:
            return RefreshTokenClaims(
                token_id=UUID(payload["jti"]),
                member_id=UUID(payload["sub"]),
                expires_at=self._expires_at(payload["exp"]),
            )
        except (KeyError, TypeError, ValueError):
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID) from None

    def verify_join_store_token(self, token: str) -> JoinStoreTokenClaims:
        payload = self._decode(token, expected_token_type="join_store")
        try:
            return JoinStoreTokenClaims(
                member_id=UUID(payload["sub"]),
                expires_at=self._expires_at(payload["exp"]),
            )
        except (KeyError, TypeError, ValueError):
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID) from None

    def _encode(self, payload: dict[str, Any]) -> str:
        header = {"alg": self._algorithm, "typ": "JWT"}
        signing_input = ".".join(
            [
                self._b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8")),
                self._b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")),
            ]
        )
        signature = hmac.new(
            self._secret_key.encode("utf-8"),
            signing_input.encode("ascii"),
            hashlib.sha256,
        ).digest()
        return f"{signing_input}.{self._b64url_encode(signature)}"

    def _decode(self, token: str, expected_token_type: str) -> dict[str, Any]:
        try:
            header_segment, payload_segment, signature_segment = token.split(".")
            signing_input = f"{header_segment}.{payload_segment}"
            header = json.loads(self._b64url_decode(header_segment))
            payload = json.loads(self._b64url_decode(payload_segment))
            actual_signature = self._b64url_decode(signature_segment)
        except (ValueError, json.JSONDecodeError):
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID) from None

        if header.get("alg") != self._algorithm or header.get("typ") != "JWT":
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)

        expected_signature = hmac.new(
            self._secret_key.encode("utf-8"),
            signing_input.encode("ascii"),
            hashlib.sha256,
        ).digest()
        if not hmac.compare_digest(actual_signature, expected_signature):
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)

        if payload.get("token_type") != expected_token_type:
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)

        exp = payload.get("exp")
        if not isinstance(exp, int):
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)
        if self._expires_at(exp) <= datetime.now(UTC):
            raise AppException(AuthErrorCode.AUTH_TOKEN_EXPIRED)

        return payload

    @staticmethod
    def _expires_at(exp: int) -> datetime:
        return datetime.fromtimestamp(exp, tz=UTC)

    @staticmethod
    def _b64url_encode(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

    @staticmethod
    def _b64url_decode(data: str) -> bytes:
        padded = data + "=" * (-len(data) % 4)
        try:
            return base64.urlsafe_b64decode(padded.encode("ascii"))
        except ValueError:
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID) from None
