from datetime import datetime, timezone
from uuid import UUID

import pytest

from app.common.error import AppException, DashboardErrorCode
from app.core.application.member.dashboard_user_usecases import (
    ArchiveDashboardMembershipUsecase,
    CreateDashboardMembershipUsecase,
    CreateDashboardUserUsecase,
    GetDashboardUserUsecase,
    ListDashboardMembershipsUsecase,
    ListDashboardUsersUsecase,
    SuspendDashboardUserUsecase,
    TransferStoreOwnerUsecase,
    UpdateDashboardMembershipUsecase,
    UpdateDashboardUserUsecase,
)
from app.core.ports.external.dashboard_auth import DashboardAdminSession
from app.core.ports.repositories.dashboard_user_repository import (
    DashboardInitialMembership,
    DashboardOwnerTransfer,
    DashboardUser,
    DashboardUserList,
    DashboardUserMembership,
)

MEMBER_ID = UUID("11111111-1111-7111-8111-111111111111")
OTHER_MEMBER_ID = UUID("22222222-2222-7222-8222-222222222222")
STORE_ID = UUID("33333333-3333-7333-8333-333333333333")
MEMBERSHIP_ID = UUID("44444444-4444-7444-8444-444444444444")
NOW = datetime(2026, 7, 9, tzinfo=timezone.utc)
ADMIN = DashboardAdminSession(member_id=str(MEMBER_ID), email="admin@example.com")


def membership(
    *,
    member_id=MEMBER_ID,
    membership_id=MEMBERSHIP_ID,
    role="manager",
    status="active",
) -> DashboardUserMembership:
    return DashboardUserMembership(
        id=membership_id,
        member_id=member_id,
        store_id=STORE_ID,
        store_name="테스트 매장",
        store_status="ACTIVE",
        store_role=role,
        status=status,
        created_at=NOW,
        updated_at=NOW,
    )


def user(*, member_id=MEMBER_ID, is_platform_admin=True) -> DashboardUser:
    return DashboardUser(
        id=member_id,
        email="owner@example.com",
        name="Owner",
        phone=None,
        oauth_provider="google",
        is_platform_admin=is_platform_admin,
        status="active",
        withdrawn_at=None,
        created_at=NOW,
        updated_at=NOW,
        memberships=[membership(member_id=member_id)],
    )


class FakeRepo:
    def __init__(self):
        self.users = {MEMBER_ID: user()}
        self.memberships = {MEMBERSHIP_ID: membership()}
        self.calls = []

    def list_users(self, **kwargs):
        self.calls.append(("list_users", kwargs))
        return DashboardUserList(items=list(self.users.values()), total=len(self.users))

    def get_user(self, member_id):
        self.calls.append(("get_user", member_id))
        return self.users.get(member_id)

    def create_user(self, **kwargs):
        self.calls.append(("create_user", kwargs))
        created = user(member_id=OTHER_MEMBER_ID, is_platform_admin=kwargs["is_platform_admin"])
        self.users[OTHER_MEMBER_ID] = created
        return created

    def update_user(self, member_id, fields):
        self.calls.append(("update_user", member_id, fields))
        return self.users.get(member_id)

    def suspend_user(self, member_id):
        self.calls.append(("suspend_user", member_id))
        return self.users.get(member_id)

    def list_memberships(self, member_id):
        self.calls.append(("list_memberships", member_id))
        if member_id not in self.users:
            return None
        return list(self.memberships.values())

    def create_or_reactivate_membership(self, **kwargs):
        self.calls.append(("create_or_reactivate_membership", kwargs))
        return membership(member_id=kwargs["member_id"], role=kwargs["store_role"])

    def update_membership(self, **kwargs):
        self.calls.append(("update_membership", kwargs))
        return self.memberships.get(kwargs["membership_id"])

    def archive_membership(self, **kwargs):
        self.calls.append(("archive_membership", kwargs))
        return membership(member_id=kwargs["member_id"], status="archived")

    def transfer_store_owner(self, **kwargs):
        self.calls.append(("transfer_store_owner", kwargs))
        return DashboardOwnerTransfer(
            store_id=kwargs["store_id"],
            owner=membership(member_id=kwargs["member_id"], role="owner"),
            previous_owner=None,
        )


def test_list_users_passes_filters_to_repository():
    repo = FakeRepo()
    result = ListDashboardUsersUsecase(repo).execute(
        query="owner",
        status="active",
        store_id=STORE_ID,
        limit=20,
    )

    assert result.total == 1
    assert repo.calls == [
        (
            "list_users",
            {"query": "owner", "status": "active", "store_id": STORE_ID, "limit": 20},
        )
    ]


def test_get_user_not_found_maps_to_dashboard_error():
    with pytest.raises(AppException) as exc:
        GetDashboardUserUsecase(FakeRepo()).execute(OTHER_MEMBER_ID)

    assert exc.value.error_code == DashboardErrorCode.DASHBOARD_USER_NOT_FOUND


def test_create_user_passes_pending_membership_contract():
    repo = FakeRepo()
    initial = DashboardInitialMembership(store_id=STORE_ID, store_role="staff")

    result = CreateDashboardUserUsecase(repo).execute(
        email="new@example.com",
        name="신규",
        phone=None,
        is_platform_admin=False,
        membership=initial,
    )

    assert result.id == OTHER_MEMBER_ID
    assert repo.calls[0][0] == "create_user"
    assert repo.calls[0][1]["membership"] == initial


def test_update_user_blocks_self_platform_admin_demotion():
    repo = FakeRepo()
    with pytest.raises(AppException) as exc:
        UpdateDashboardUserUsecase(repo).execute(
            MEMBER_ID,
            {"is_platform_admin": False},
            ADMIN,
        )

    assert exc.value.error_code == DashboardErrorCode.DASHBOARD_SELF_LOCKOUT_FORBIDDEN
    assert repo.calls == []


def test_update_user_blocks_self_suspend():
    repo = FakeRepo()
    with pytest.raises(AppException) as exc:
        UpdateDashboardUserUsecase(repo).execute(
            MEMBER_ID,
            {"status": "suspended"},
            ADMIN,
        )

    assert exc.value.error_code == DashboardErrorCode.DASHBOARD_SELF_LOCKOUT_FORBIDDEN
    assert repo.calls == []


def test_suspend_user_blocks_self_lockout():
    repo = FakeRepo()
    with pytest.raises(AppException) as exc:
        SuspendDashboardUserUsecase(repo).execute(MEMBER_ID, ADMIN)

    assert exc.value.error_code == DashboardErrorCode.DASHBOARD_SELF_LOCKOUT_FORBIDDEN
    assert repo.calls == []


def test_membership_usecases_map_not_found_errors():
    repo = FakeRepo()
    missing = UUID("55555555-5555-7555-8555-555555555555")

    with pytest.raises(AppException) as exc:
        ListDashboardMembershipsUsecase(repo).execute(missing)
    assert exc.value.error_code == DashboardErrorCode.DASHBOARD_USER_NOT_FOUND

    with pytest.raises(AppException) as exc:
        UpdateDashboardMembershipUsecase(repo).execute(
            member_id=MEMBER_ID,
            membership_id=missing,
            fields={"store_role": "viewer"},
        )
    assert exc.value.error_code == DashboardErrorCode.DASHBOARD_MEMBERSHIP_NOT_FOUND


def test_membership_mutations_delegate_to_repository():
    repo = FakeRepo()

    created = CreateDashboardMembershipUsecase(repo).execute(
        member_id=MEMBER_ID,
        store_id=STORE_ID,
        store_role="manager",
    )
    updated = UpdateDashboardMembershipUsecase(repo).execute(
        member_id=MEMBER_ID,
        membership_id=MEMBERSHIP_ID,
        fields={"store_role": "viewer"},
    )
    archived = ArchiveDashboardMembershipUsecase(repo).execute(
        member_id=MEMBER_ID,
        membership_id=MEMBERSHIP_ID,
    )
    transferred = TransferStoreOwnerUsecase(repo).execute(store_id=STORE_ID, member_id=OTHER_MEMBER_ID)

    assert created.store_role == "manager"
    assert updated.id == MEMBERSHIP_ID
    assert archived.status == "archived"
    assert transferred.owner.store_role == "owner"
    assert [call[0] for call in repo.calls] == [
        "create_or_reactivate_membership",
        "update_membership",
        "archive_membership",
        "transfer_store_owner",
    ]
