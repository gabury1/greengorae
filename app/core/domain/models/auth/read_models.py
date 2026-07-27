"""회원·매장·소속·초대·리프레시토큰의 인증/조직 도메인 값객체."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from app.core.domain.models.member.member import OauthProvider


# 값 목록은 도메인 enum 이 소유한다 — 손으로 베끼면 갈린다(실제로 naver 가 도메인·DB 에만 있고 여기엔 없었다).
OAuthProvider = OauthProvider
StoreRole = Literal["owner", "manager", "staff", "viewer"]
MemberStatus = Literal["active", "suspended"]
MembershipStatus = Literal["active", "archived"]
StoreStatus = Literal["ACTIVE", "INACTIVE", "ONBOARDING", "ARCHIVED"]


@dataclass(frozen=True)
class AuthMember:
    id: UUID
    email: str | None
    name: str | None
    oauth_provider: OAuthProvider
    status: MemberStatus
    withdrawn_at: datetime | None


@dataclass(frozen=True)
class AuthStore:
    id: UUID
    name: str
    address: str
    status: StoreStatus


@dataclass(frozen=True)
class AuthMembership:
    id: UUID
    member_id: UUID
    store_id: UUID
    store_role: StoreRole
    status: MembershipStatus


@dataclass(frozen=True)
class AuthMembershipContext:
    member: AuthMember
    store: AuthStore
    membership: AuthMembership


@dataclass(frozen=True)
class AuthInvitation:
    id: UUID
    store_id: UUID
    invite_role: StoreRole
    expires_at: datetime
    revoked_at: datetime | None
    used_at: datetime | None


@dataclass(frozen=True)
class StoreInvitationIssued:
    store_id: UUID
    connection_key: str
    invite_role: StoreRole
    expires_at: datetime


@dataclass(frozen=True)
class StoreInvitationRevoked:
    store_id: UUID
    invite_role: StoreRole
    revoked_count: int


@dataclass(frozen=True)
class AuthRefreshToken:
    id: UUID
    member_id: UUID
    expires_at: datetime
    revoked_at: datetime | None
