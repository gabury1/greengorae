from typing import Literal
from uuid import UUID

from pydantic import BaseModel


OAuthProvider = Literal["kakao", "naver", "google", "apple"]


class SocialLoginRequest(BaseModel):
    provider: OAuthProvider
    provider_token: str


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
