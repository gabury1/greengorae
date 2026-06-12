from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


OAuthProvider = Literal["kakao", "google", "apple"]
OAuthCredentialType = Literal["authorization_code", "access_token", "id_token"]


class SocialLoginRequest(BaseModel):
    provider: OAuthProvider
    credential_type: OAuthCredentialType
    credential: str = Field(min_length=1)
    raw_nonce: str | None = None
    provider_client_id: str | None = None


class JoinStoreRequest(BaseModel):
    join_store_token: str
    invite_code: str


class RefreshTokenRequest(BaseModel):
    refresh_token: str


class LogoutRequest(BaseModel):
    refresh_token: str


class DevAuthTokenRequest(BaseModel):
    member_id: UUID | None = None
    store_id: UUID | None = None
