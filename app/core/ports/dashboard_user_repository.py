from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID


DashboardMemberStatus = Literal["active", "suspended"]
DashboardMembershipRole = Literal["owner", "manager", "staff", "viewer"]
DashboardMembershipStatus = Literal["active", "archived"]


@dataclass(frozen=True)
class DashboardUserMembership:
    id: UUID
    member_id: UUID
    store_id: UUID
    store_name: str
    store_status: str
    store_role: DashboardMembershipRole
    status: DashboardMembershipStatus
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class DashboardUser:
    id: UUID
    email: str | None
    name: str
    phone: str | None
    oauth_provider: str | None
    is_platform_admin: bool
    status: DashboardMemberStatus
    withdrawn_at: datetime | None
    created_at: datetime
    updated_at: datetime
    memberships: list[DashboardUserMembership]


@dataclass(frozen=True)
class DashboardUserList:
    items: list[DashboardUser]
    total: int


@dataclass(frozen=True)
class DashboardInitialMembership:
    store_id: UUID
    store_role: DashboardMembershipRole


@dataclass(frozen=True)
class DashboardOwnerTransfer:
    store_id: UUID
    owner: DashboardUserMembership
    previous_owner: DashboardUserMembership | None


class DashboardUserRepository(Protocol):
    def list_users(
        self,
        *,
        query: str | None = None,
        status: DashboardMemberStatus | None = None,
        store_id: UUID | None = None,
        limit: int = 50,
    ) -> DashboardUserList: ...

    def get_user(self, member_id: UUID) -> DashboardUser | None: ...

    def create_user(
        self,
        *,
        email: str,
        name: str,
        phone: str | None,
        is_platform_admin: bool,
        membership: DashboardInitialMembership | None = None,
    ) -> DashboardUser: ...

    def update_user(self, member_id: UUID, fields: dict) -> DashboardUser | None: ...

    def suspend_user(self, member_id: UUID) -> DashboardUser | None: ...

    def list_memberships(self, member_id: UUID) -> list[DashboardUserMembership] | None: ...

    def create_or_reactivate_membership(
        self,
        *,
        member_id: UUID,
        store_id: UUID,
        store_role: DashboardMembershipRole,
    ) -> DashboardUserMembership: ...

    def update_membership(
        self,
        *,
        member_id: UUID,
        membership_id: UUID,
        fields: dict,
    ) -> DashboardUserMembership | None: ...

    def archive_membership(
        self,
        *,
        member_id: UUID,
        membership_id: UUID,
    ) -> DashboardUserMembership | None: ...

    def transfer_store_owner(
        self,
        *,
        store_id: UUID,
        member_id: UUID,
    ) -> DashboardOwnerTransfer: ...
