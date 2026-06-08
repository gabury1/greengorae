from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable
from uuid import UUID

from app.core.ports.auth_repository import StoreRole


@dataclass(frozen=True)
class AccessTokenClaims:
    member_id: UUID
    store_id: UUID
    store_role: StoreRole
    expires_at: datetime


@dataclass(frozen=True)
class RefreshTokenClaims:
    token_id: UUID
    member_id: UUID
    expires_at: datetime


@dataclass(frozen=True)
class JoinStoreTokenClaims:
    member_id: UUID
    expires_at: datetime


@runtime_checkable
class TokenIssuer(Protocol):
    def issue_access_token(self, claims: AccessTokenClaims) -> str: ...

    def issue_refresh_token(self, claims: RefreshTokenClaims) -> str: ...

    def issue_join_store_token(self, claims: JoinStoreTokenClaims) -> str: ...


@runtime_checkable
class TokenVerifier(Protocol):
    def verify_access_token(self, token: str) -> AccessTokenClaims: ...

    def verify_refresh_token(self, token: str) -> RefreshTokenClaims: ...

    def verify_join_store_token(self, token: str) -> JoinStoreTokenClaims: ...
