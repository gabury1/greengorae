from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol, runtime_checkable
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


@runtime_checkable
class AuthRepository(Protocol):
    def find_or_create_member_by_oauth(
        self,
        oauth_provider: OAuthProvider,
        oauth_subject: str,
        email: str | None,
        name: str | None,
        email_verified: bool = False,
    ) -> AuthMember: ...

    def find_active_membership_context_by_member_id(
        self,
        member_id: UUID,
    ) -> AuthMembershipContext | None: ...

    def find_active_membership_context_by_member_id_and_store_id(
        self,
        member_id: UUID,
        store_id: UUID,
    ) -> AuthMembershipContext | None: ...

    def ensure_dev_membership_context(self) -> AuthMembershipContext: ...

    def use_invitation_to_create_membership(
        self,
        member_id: UUID,
        invite_code: str,
    ) -> AuthMembershipContext: ...

    def create_store_invitation(
        self,
        store_id: UUID,
        connection_key: str,
        invite_role: StoreRole,
        expires_at: datetime,
        created_by_member_id: UUID | None,
    ) -> None: ...

    def revoke_active_store_invitation(
        self,
        store_id: UUID,
        invite_role: StoreRole,
    ) -> int: ...

    def create_refresh_token(
        self,
        token_id: UUID,
        member_id: UUID,
        expires_at: datetime,
    ) -> AuthRefreshToken: ...

    def find_refresh_token(self, token_id: UUID) -> AuthRefreshToken | None: ...

    def rotate_refresh_token(
        self,
        current_token_id: UUID,
        next_token_id: UUID,
        member_id: UUID,
        expires_at: datetime,
    ) -> AuthRefreshToken: ...

    def revoke_refresh_token(self, token_id: UUID) -> None: ...
