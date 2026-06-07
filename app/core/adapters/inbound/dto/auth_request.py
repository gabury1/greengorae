from typing import Literal

from pydantic import BaseModel


OAuthProvider = Literal["kakao", "naver", "google", "apple"]


class SocialLoginRequest(BaseModel):
    provider: OAuthProvider
    provider_token: str


class JoinStoreRequest(BaseModel):
    social_session_token: str
    invite_code: str


class RefreshTokenRequest(BaseModel):
    refresh_token: str


class LogoutRequest(BaseModel):
    refresh_token: str
