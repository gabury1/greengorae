# `AuthRepository` 포트의 반환 DTO. O3-0에서 `ports/auth_repository.py` 인라인 정의를
# move-only로 이관(§4-2/§8 precondition 3). 필드·의미 불변 — 원본은
# `ports/auth_repository.py:1-79`(이관 전) 참조.
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID


OAuthProvider = Literal["kakao", "google", "apple"]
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
