from datetime import datetime, timezone
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import (
    get_archive_dashboard_membership_usecase,
    get_create_dashboard_membership_usecase,
    get_create_dashboard_user_usecase,
    get_dashboard_admin_session,
    get_dashboard_user_usecase,
    get_list_dashboard_memberships_usecase,
    get_list_dashboard_users_usecase,
    get_suspend_dashboard_user_usecase,
    get_transfer_store_owner_usecase,
    get_update_dashboard_membership_usecase,
    get_update_dashboard_user_usecase,
)
from app.common.error import AppException, DashboardErrorCode
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.ports.external.dashboard_auth import DashboardAdminSession
from app.core.ports.repositories.dashboard_user_repository import (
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


def _membership(*, member_id=MEMBER_ID, role="manager", status="active"):
    return DashboardUserMembership(
        id=MEMBERSHIP_ID,
        member_id=member_id,
        store_id=STORE_ID,
        store_name="테스트 매장",
        store_status="ACTIVE",
        store_role=role,
        status=status,
        created_at=NOW,
        updated_at=NOW,
    )


def _user(*, member_id=MEMBER_ID, status="active"):
    return DashboardUser(
        id=member_id,
        email="owner@example.com",
        name="Owner",
        phone="010-0000-0000",
        oauth_provider="kakao",
        is_platform_admin=True,
        status=status,
        withdrawn_at=None,
        created_at=NOW,
        updated_at=NOW,
        memberships=[_membership(member_id=member_id)],
    )


class FakeListUsers:
    def __init__(self):
        self.calls = []

    def execute(self, **kwargs):
        self.calls.append(kwargs)
        return DashboardUserList(items=[_user()], total=1)


class FakeGetUser:
    def execute(self, member_id):
        return _user(member_id=member_id)


class FakeCreateUser:
    def __init__(self):
        self.calls = []

    def execute(self, **kwargs):
        self.calls.append(kwargs)
        return _user(member_id=OTHER_MEMBER_ID)


class FakeUpdateUser:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    def execute(self, member_id, fields, admin):
        self.calls.append((member_id, fields, admin))
        if self.error is not None:
            raise AppException(self.error)
        return _user(member_id=member_id, status=fields.get("status", "active"))


class FakeSuspendUser:
    def execute(self, member_id, admin):
        return _user(member_id=member_id, status="suspended")


class FakeListMemberships:
    def execute(self, member_id):
        return [_membership(member_id=member_id)]


class FakeCreateMembership:
    def __init__(self):
        self.calls = []

    def execute(self, **kwargs):
        self.calls.append(kwargs)
        return _membership(member_id=kwargs["member_id"], role=kwargs["store_role"])


class FakeUpdateMembership:
    def __init__(self, error=None):
        self.error = error

    def execute(self, **kwargs):
        if self.error is not None:
            raise AppException(self.error)
        return _membership(member_id=kwargs["member_id"], role=kwargs["fields"].get("store_role", "manager"))


class FakeArchiveMembership:
    def execute(self, **kwargs):
        return _membership(member_id=kwargs["member_id"], status="archived")


class FakeTransferOwner:
    def execute(self, **kwargs):
        return DashboardOwnerTransfer(
            store_id=kwargs["store_id"],
            owner=_membership(member_id=kwargs["member_id"], role="owner"),
            previous_owner=None,
        )


def build_client(**overrides):
    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    app.dependency_overrides[get_dashboard_admin_session] = lambda: DashboardAdminSession(
        member_id=str(MEMBER_ID),
        email="admin@example.com",
    )
    app.dependency_overrides[get_list_dashboard_users_usecase] = lambda: overrides.get(
        "list_users", FakeListUsers()
    )
    app.dependency_overrides[get_dashboard_user_usecase] = lambda: overrides.get("get_user", FakeGetUser())
    app.dependency_overrides[get_create_dashboard_user_usecase] = lambda: overrides.get(
        "create_user", FakeCreateUser()
    )
    app.dependency_overrides[get_update_dashboard_user_usecase] = lambda: overrides.get(
        "update_user", FakeUpdateUser()
    )
    app.dependency_overrides[get_suspend_dashboard_user_usecase] = lambda: overrides.get(
        "suspend_user", FakeSuspendUser()
    )
    app.dependency_overrides[get_list_dashboard_memberships_usecase] = lambda: overrides.get(
        "list_memberships", FakeListMemberships()
    )
    app.dependency_overrides[get_create_dashboard_membership_usecase] = lambda: overrides.get(
        "create_membership", FakeCreateMembership()
    )
    app.dependency_overrides[get_update_dashboard_membership_usecase] = lambda: overrides.get(
        "update_membership", FakeUpdateMembership()
    )
    app.dependency_overrides[get_archive_dashboard_membership_usecase] = lambda: overrides.get(
        "archive_membership", FakeArchiveMembership()
    )
    app.dependency_overrides[get_transfer_store_owner_usecase] = lambda: overrides.get(
        "transfer_owner", FakeTransferOwner()
    )
    return TestClient(app)


def test_list_users_returns_success_envelope_and_passes_filters():
    lister = FakeListUsers()
    client = build_client(list_users=lister)

    response = client.get(f"/api/v1/dashboard/users?q=owner&status=active&store_id={STORE_ID}&limit=25")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == 200
    assert body["data"]["total"] == 1
    assert body["data"]["items"][0]["oauth_provider"] == "kakao"
    assert body["data"]["items"][0]["memberships"][0]["store_id"] == str(STORE_ID)
    assert lister.calls == [{"query": "owner", "status": "active", "store_id": STORE_ID, "limit": 25}]


def test_create_user_returns_201_and_pending_membership_payload():
    creator = FakeCreateUser()
    response = build_client(create_user=creator).post(
        "/api/v1/dashboard/users",
        json={
            "email": " NEW@EXAMPLE.COM ",
            "name": "신규",
            "phone": " 010 ",
            "membership": {"store_id": str(STORE_ID), "store_role": "staff"},
        },
    )

    assert response.status_code == 201
    assert response.json()["data"]["id"] == str(OTHER_MEMBER_ID)
    assert creator.calls[0]["email"] == "new@example.com"
    assert creator.calls[0]["membership"].store_id == STORE_ID


def test_user_detail_patch_and_delete_routes():
    update = FakeUpdateUser()
    client = build_client(update_user=update)

    detail = client.get(f"/api/v1/dashboard/users/{MEMBER_ID}")
    patch = client.patch(f"/api/v1/dashboard/users/{MEMBER_ID}", json={"name": "새 이름"})
    delete = client.delete(f"/api/v1/dashboard/users/{MEMBER_ID}")

    assert detail.status_code == 200
    assert patch.status_code == 200
    assert delete.status_code == 200
    assert update.calls[0][1] == {"name": "새 이름"}
    assert delete.json()["data"]["status"] == "suspended"


def test_self_lockout_error_returns_403_envelope():
    client = build_client(
        update_user=FakeUpdateUser(error=DashboardErrorCode.DASHBOARD_SELF_LOCKOUT_FORBIDDEN)
    )

    response = client.patch(f"/api/v1/dashboard/users/{MEMBER_ID}", json={"is_platform_admin": False})

    assert response.status_code == 403
    assert response.json()["code"] == "DASHBOARD_SELF_LOCKOUT_FORBIDDEN"


def test_membership_routes_and_owner_transfer():
    creator = FakeCreateMembership()
    client = build_client(create_membership=creator)

    list_res = client.get(f"/api/v1/dashboard/users/{MEMBER_ID}/memberships")
    create_res = client.post(
        f"/api/v1/dashboard/users/{MEMBER_ID}/memberships",
        json={"store_id": str(STORE_ID), "store_role": "manager"},
    )
    patch_res = client.patch(
        f"/api/v1/dashboard/users/{MEMBER_ID}/memberships/{MEMBERSHIP_ID}",
        json={"store_role": "viewer"},
    )
    delete_res = client.delete(f"/api/v1/dashboard/users/{MEMBER_ID}/memberships/{MEMBERSHIP_ID}")
    transfer_res = client.put(
        f"/api/v1/dashboard/stores/{STORE_ID}/owner",
        json={"member_id": str(OTHER_MEMBER_ID)},
    )

    assert list_res.status_code == 200
    assert create_res.status_code == 200
    assert patch_res.json()["data"]["store_role"] == "viewer"
    assert delete_res.json()["data"]["status"] == "archived"
    assert transfer_res.json()["data"]["owner"]["member_id"] == str(OTHER_MEMBER_ID)
    assert creator.calls[0] == {
        "member_id": MEMBER_ID,
        "store_id": STORE_ID,
        "store_role": "manager",
    }


def test_last_owner_archive_error_returns_409_envelope():
    client = build_client(
        update_membership=FakeUpdateMembership(error=DashboardErrorCode.DASHBOARD_LAST_OWNER_FORBIDDEN)
    )

    response = client.patch(
        f"/api/v1/dashboard/users/{MEMBER_ID}/memberships/{MEMBERSHIP_ID}",
        json={"status": "archived"},
    )

    assert response.status_code == 409
    assert response.json()["code"] == "DASHBOARD_LAST_OWNER_FORBIDDEN"
