from uuid import UUID

from app.common.error import AppException, DashboardErrorCode
from app.core.ports.dashboard_auth import DashboardAdminSession
from app.core.ports.dashboard_user_repository import (
    DashboardInitialMembership,
    DashboardMembershipRole,
    DashboardMemberStatus,
    DashboardUserRepository,
)


class ListDashboardUsersUsecase:
    def __init__(self, repository: DashboardUserRepository):
        self.repository = repository

    def execute(
        self,
        *,
        query: str | None = None,
        status: DashboardMemberStatus | None = None,
        store_id: UUID | None = None,
        limit: int = 50,
    ):
        return self.repository.list_users(
            query=query,
            status=status,
            store_id=store_id,
            limit=limit,
        )


class GetDashboardUserUsecase:
    def __init__(self, repository: DashboardUserRepository):
        self.repository = repository

    def execute(self, member_id: UUID):
        user = self.repository.get_user(member_id)
        if user is None:
            raise AppException(DashboardErrorCode.DASHBOARD_USER_NOT_FOUND)
        return user


class CreateDashboardUserUsecase:
    def __init__(self, repository: DashboardUserRepository):
        self.repository = repository

    def execute(
        self,
        *,
        email: str,
        name: str,
        phone: str | None,
        is_platform_admin: bool,
        membership: DashboardInitialMembership | None = None,
    ):
        return self.repository.create_user(
            email=email,
            name=name,
            phone=phone,
            is_platform_admin=is_platform_admin,
            membership=membership,
        )


class UpdateDashboardUserUsecase:
    def __init__(self, repository: DashboardUserRepository):
        self.repository = repository

    def execute(self, member_id: UUID, fields: dict, admin: DashboardAdminSession):
        if _would_self_lockout(member_id, fields, admin):
            raise AppException(DashboardErrorCode.DASHBOARD_SELF_LOCKOUT_FORBIDDEN)
        user = self.repository.update_user(member_id, fields)
        if user is None:
            raise AppException(DashboardErrorCode.DASHBOARD_USER_NOT_FOUND)
        return user


class SuspendDashboardUserUsecase:
    def __init__(self, repository: DashboardUserRepository):
        self.repository = repository

    def execute(self, member_id: UUID, admin: DashboardAdminSession):
        if str(member_id) == str(admin.member_id):
            raise AppException(DashboardErrorCode.DASHBOARD_SELF_LOCKOUT_FORBIDDEN)
        user = self.repository.suspend_user(member_id)
        if user is None:
            raise AppException(DashboardErrorCode.DASHBOARD_USER_NOT_FOUND)
        return user


class ListDashboardMembershipsUsecase:
    def __init__(self, repository: DashboardUserRepository):
        self.repository = repository

    def execute(self, member_id: UUID):
        memberships = self.repository.list_memberships(member_id)
        if memberships is None:
            raise AppException(DashboardErrorCode.DASHBOARD_USER_NOT_FOUND)
        return memberships


class CreateDashboardMembershipUsecase:
    def __init__(self, repository: DashboardUserRepository):
        self.repository = repository

    def execute(self, *, member_id: UUID, store_id: UUID, store_role: DashboardMembershipRole):
        return self.repository.create_or_reactivate_membership(
            member_id=member_id,
            store_id=store_id,
            store_role=store_role,
        )


class UpdateDashboardMembershipUsecase:
    def __init__(self, repository: DashboardUserRepository):
        self.repository = repository

    def execute(self, *, member_id: UUID, membership_id: UUID, fields: dict):
        membership = self.repository.update_membership(
            member_id=member_id,
            membership_id=membership_id,
            fields=fields,
        )
        if membership is None:
            raise AppException(DashboardErrorCode.DASHBOARD_MEMBERSHIP_NOT_FOUND)
        return membership


class ArchiveDashboardMembershipUsecase:
    def __init__(self, repository: DashboardUserRepository):
        self.repository = repository

    def execute(self, *, member_id: UUID, membership_id: UUID):
        membership = self.repository.archive_membership(
            member_id=member_id,
            membership_id=membership_id,
        )
        if membership is None:
            raise AppException(DashboardErrorCode.DASHBOARD_MEMBERSHIP_NOT_FOUND)
        return membership


class TransferStoreOwnerUsecase:
    def __init__(self, repository: DashboardUserRepository):
        self.repository = repository

    def execute(self, *, store_id: UUID, member_id: UUID):
        return self.repository.transfer_store_owner(store_id=store_id, member_id=member_id)


def _would_self_lockout(member_id: UUID, fields: dict, admin: DashboardAdminSession) -> bool:
    if str(member_id) != str(admin.member_id):
        return False
    if fields.get("is_platform_admin") is False:
        return True
    if fields.get("status") == "suspended":
        return True
    return False
