# `DashboardUserRepository` 포트의 반환 DTO. O3-0에서 `ports/dashboard_user_repository.py`
# 인라인 정의를 move-only로 이관(§4-2/§8 precondition 3). 필드·의미 불변 — 원본은
# `ports/dashboard_user_repository.py:1-57`(이관 전) 참조.
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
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
