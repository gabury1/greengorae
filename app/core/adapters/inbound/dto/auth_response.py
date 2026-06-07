from typing import Literal, Optional

from pydantic import BaseModel


StoreRole = Literal["owner", "manager", "staff", "viewer"]
MembershipStatus = Literal["active", "none"]
OAuthProvider = Literal["kakao", "naver", "google", "apple"]


class SocialLoginResponse(BaseModel):
    member_id: str
    store_id: Optional[str] = None
    store_role: Optional[StoreRole] = None
    membership_status: MembershipStatus
    requires_store_invite: bool
    social_session_token: Optional[str] = None
    access_token: Optional[str] = None
    refresh_token: Optional[str] = None


class JoinStoreResponse(BaseModel):
    member_id: str
    store_id: str
    store_role: StoreRole
    membership_status: Literal["active"]
    access_token: str
    refresh_token: str


class RefreshTokenResponse(BaseModel):
    access_token: str
    refresh_token: str


class LogoutResponse(BaseModel):
    logged_out: bool


class AuthMeMemberResponse(BaseModel):
    id: str
    email: str
    display_name: str
    provider: OAuthProvider


class AuthMeStoreResponse(BaseModel):
    id: str
    name: str


class AuthMeMembershipResponse(BaseModel):
    role: StoreRole
    status: Literal["active"]


class AuthMeResponse(BaseModel):
    member: AuthMeMemberResponse
    store: AuthMeStoreResponse
    membership: AuthMeMembershipResponse
