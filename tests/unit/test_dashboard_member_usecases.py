from datetime import datetime, timezone
from uuid import UUID

import pytest

from app.common.error import AppException, MemberErrorCode
from app.core.application.member.admin_usecases import (
    CreateMemberUsecase,
    GetMemberUsecase,
    ListMembersUsecase,
    SuspendMemberUsecase,
    UpdateMemberUsecase,
)
from app.core.application.membership.admin_membership_usecases import (
    ArchiveMembershipUsecase,
    CreateMembershipUsecase,
    ListMembershipsUsecase,
    TransferStoreOwnerUsecase,
    UpdateMembershipUsecase,
)
from app.core.ports.external.dashboard_auth import DashboardSession
from app.core.ports.contracts.member import (
    DashboardInitialMembership,
    DashboardOwnerTransfer,
    DashboardMember,
    DashboardMemberList,
    DashboardMembership,
)

MEMBER_ID = UUID("11111111-1111-7111-8111-111111111111")
OTHER_MEMBER_ID = UUID("22222222-2222-7222-8222-222222222222")
STORE_ID = UUID("33333333-3333-7333-8333-333333333333")
MEMBERSHIP_ID = UUID("44444444-4444-7444-8444-444444444444")
NOW = datetime(2026, 7, 9, tzinfo=timezone.utc)
# 세션은 활성 platform admin 에게만 발급된다(저장소 조회 셋 전부 is_platform_admin is True 조건).
ADMIN = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)


def membership(
    *,
    member_id=MEMBER_ID,
    membership_id=MEMBERSHIP_ID,
    role="manager",
    status="active",
) -> DashboardMembership:
    return DashboardMembership(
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


def user(*, member_id=MEMBER_ID, is_platform_admin=True) -> DashboardMember:
    return DashboardMember(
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

    # Fake 시그니처를 포트(AdminMemberRepository·AdminMembershipRepository)와 1:1로 맞춘다 — 포트 파라미터를
    # 이름만 바꿔도 여기가 TypeError로 빨개져, keyword 계약 드리프트를 유스케이스 테스트가 잡는다.
    def list_members(self, *, query=None, status=None, store_id=None, limit=50):
        self.calls.append(
            ("list_members", {"query": query, "status": status, "store_id": store_id, "limit": limit})
        )
        return DashboardMemberList(items=list(self.users.values()), total=len(self.users))

    def get_member(self, member_id):
        self.calls.append(("get_member", member_id))
        return self.users.get(member_id)

    def create_member(self, *, email, name, phone, is_platform_admin, membership=None):
        self.calls.append(
            (
                "create_member",
                {
                    "email": email,
                    "name": name,
                    "phone": phone,
                    "is_platform_admin": is_platform_admin,
                    "membership": membership,
                },
            )
        )
        created = user(member_id=OTHER_MEMBER_ID, is_platform_admin=is_platform_admin)
        self.users[OTHER_MEMBER_ID] = created
        return created

    def update_member(self, member_id, fields):
        self.calls.append(("update_member", member_id, fields))
        return self.users.get(member_id)

    def suspend_member(self, member_id, *, by_member_id, by_is_platform_admin):
        # 자기잠금 판정은 엔티티가 진다 — 대역은 그 판정에 필요한 사실이 실제로 내려오는지만 기록한다.
        if by_member_id == member_id and by_is_platform_admin:
            raise AppException(MemberErrorCode.DASHBOARD_SELF_LOCKOUT_FORBIDDEN)
        self.calls.append(("suspend_member", member_id))
        return self.users.get(member_id)

    def list_memberships(self, member_id):
        self.calls.append(("list_memberships", member_id))
        if member_id not in self.users:
            return None
        return list(self.memberships.values())

    def create_or_reactivate_membership(self, *, member_id, store_id, store_role):
        self.calls.append(
            (
                "create_or_reactivate_membership",
                {"member_id": member_id, "store_id": store_id, "store_role": store_role},
            )
        )
        return membership(member_id=member_id, role=store_role)

    def update_membership(self, *, member_id, membership_id, fields):
        self.calls.append(
            ("update_membership", {"member_id": member_id, "membership_id": membership_id, "fields": fields})
        )
        return self.memberships.get(membership_id)

    def archive_membership(self, *, member_id, membership_id):
        self.calls.append(("archive_membership", {"member_id": member_id, "membership_id": membership_id}))
        # 포트 계약: 대상 멤버십이 없으면 None(→ 유스케이스가 NOT_FOUND로 승격).
        if membership_id not in self.memberships:
            return None
        return membership(member_id=member_id, status="archived")

    def transfer_store_owner(self, *, store_id, member_id):
        self.calls.append(("transfer_store_owner", {"store_id": store_id, "member_id": member_id}))
        return DashboardOwnerTransfer(
            store_id=store_id,
            owner=membership(member_id=member_id, role="owner"),
            previous_owner=None,
        )


def test_list_users_passes_filters_to_repository():
    repo = FakeRepo()
    result = ListMembersUsecase(repo).execute(
        query="owner",
        status="active",
        store_id=STORE_ID,
        limit=20,
    )

    assert result.total == 1
    assert repo.calls == [
        (
            "list_members",
            {"query": "owner", "status": "active", "store_id": STORE_ID, "limit": 20},
        )
    ]


def test_get_user_not_found_maps_to_dashboard_error():
    with pytest.raises(AppException) as exc:
        GetMemberUsecase(FakeRepo()).execute(OTHER_MEMBER_ID)

    assert exc.value.error_code == MemberErrorCode.DASHBOARD_USER_NOT_FOUND


def test_create_user_passes_pending_membership_contract():
    repo = FakeRepo()
    initial = DashboardInitialMembership(store_id=STORE_ID, store_role="staff")

    result = CreateMemberUsecase(repo).execute(
        email="new@example.com",
        name="신규",
        phone=None,
        is_platform_admin=False,
        membership=initial,
    )

    assert result.id == OTHER_MEMBER_ID
    assert repo.calls[0][0] == "create_member"
    assert repo.calls[0][1]["membership"] == initial


def test_create_user_normalizes_email_before_repository():
    # B-2: 정규화의 단일 소유자는 유스케이스. non-HTTP 호출자가 원문을 넣어도
    # strip+lower된 값이 저장소로 내려가야 대소문자 중복·pending 흡수 불일치를 막는다.
    repo = FakeRepo()

    CreateMemberUsecase(repo).execute(
        email="  Foo@X.COM  ",
        name="신규",
        phone=None,
        is_platform_admin=False,
    )

    assert repo.calls[0][0] == "create_member"
    assert repo.calls[0][1]["email"] == "foo@x.com"


def test_update_user_normalizes_email_in_fields():
    # PATCH 경로도 같은 소유자. fields dict 안의 email만 정규화하고 나머지 계약은 그대로.
    repo = FakeRepo()

    UpdateMemberUsecase(repo).execute(
        MEMBER_ID,
        {"email": "  Bar@Y.COM  ", "name": "새이름"},
        ADMIN,
    )

    call = next(c for c in repo.calls if c[0] == "update_member")
    assert call[2] == {"email": "bar@y.com", "name": "새이름"}


def test_update_user_without_email_leaves_fields_untouched():
    # email 키가 없으면 fields를 건드리지 않는다(PATCH 세만틱 보존).
    repo = FakeRepo()

    UpdateMemberUsecase(repo).execute(MEMBER_ID, {"name": "새이름"}, ADMIN)

    call = next(c for c in repo.calls if c[0] == "update_member")
    assert call[2] == {"name": "새이름"}


def test_update_user_blocks_self_platform_admin_demotion():
    repo = FakeRepo()
    with pytest.raises(AppException) as exc:
        UpdateMemberUsecase(repo).execute(
            MEMBER_ID,
            {"is_platform_admin": False},
            ADMIN,
        )

    assert exc.value.error_code == MemberErrorCode.DASHBOARD_SELF_LOCKOUT_FORBIDDEN
    assert repo.calls == []


def test_update_user_blocks_self_suspend():
    repo = FakeRepo()
    with pytest.raises(AppException) as exc:
        UpdateMemberUsecase(repo).execute(
            MEMBER_ID,
            {"status": "suspended"},
            ADMIN,
        )

    assert exc.value.error_code == MemberErrorCode.DASHBOARD_SELF_LOCKOUT_FORBIDDEN
    assert repo.calls == []


def test_suspend_user_blocks_self_lockout():
    repo = FakeRepo()
    with pytest.raises(AppException) as exc:
        SuspendMemberUsecase(repo).execute(MEMBER_ID, ADMIN)

    assert exc.value.error_code == MemberErrorCode.DASHBOARD_SELF_LOCKOUT_FORBIDDEN
    assert repo.calls == []


def test_membership_usecases_map_not_found_errors():
    repo = FakeRepo()
    missing = UUID("55555555-5555-7555-8555-555555555555")

    with pytest.raises(AppException) as exc:
        ListMembershipsUsecase(repo).execute(missing)
    assert exc.value.error_code == MemberErrorCode.DASHBOARD_USER_NOT_FOUND

    with pytest.raises(AppException) as exc:
        UpdateMembershipUsecase(repo).execute(
            member_id=MEMBER_ID,
            membership_id=missing,
            fields={"store_role": "viewer"},
        )
    assert exc.value.error_code == MemberErrorCode.DASHBOARD_MEMBERSHIP_NOT_FOUND


def test_membership_mutations_delegate_to_repository():
    repo = FakeRepo()

    created = CreateMembershipUsecase(repo).execute(
        member_id=MEMBER_ID,
        store_id=STORE_ID,
        store_role="manager",
    )
    updated = UpdateMembershipUsecase(repo).execute(
        member_id=MEMBER_ID,
        membership_id=MEMBERSHIP_ID,
        fields={"store_role": "viewer"},
    )
    archived = ArchiveMembershipUsecase(repo).execute(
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


# 저장소가 None(미존재)을 돌려줄 때 유스케이스가 NOT_FOUND로 승격하는 세 경로.
# 유스케이스의 `if x is None: raise` 가드가 없으면, 라우터가 None을 응답 매퍼에 넘겨
# AttributeError → 404여야 할 것이 500이 된다. 단 어느 매퍼인지는 경로마다 다르다:
#   update_member·suspend_member  → dashboard_router._user_response(None)     (:232·:262)
#   archive_membership        → dashboard_router._membership_response(None) (:326)  ← 에러코드도 MEMBERSHIP_NOT_FOUND
MISSING_MEMBER_ID = UUID("55555555-5555-7555-8555-555555555555")


def test_update_user_missing_member_maps_to_not_found():
    repo = FakeRepo()
    with pytest.raises(AppException) as exc:
        UpdateMemberUsecase(repo).execute(MISSING_MEMBER_ID, {"name": "새이름"}, ADMIN)

    assert exc.value.error_code == MemberErrorCode.DASHBOARD_USER_NOT_FOUND


def test_suspend_user_missing_member_maps_to_not_found():
    repo = FakeRepo()
    with pytest.raises(AppException) as exc:
        SuspendMemberUsecase(repo).execute(MISSING_MEMBER_ID, ADMIN)

    assert exc.value.error_code == MemberErrorCode.DASHBOARD_USER_NOT_FOUND


def test_archive_membership_missing_maps_to_not_found():
    repo = FakeRepo()
    with pytest.raises(AppException) as exc:
        ArchiveMembershipUsecase(repo).execute(
            member_id=MEMBER_ID,
            membership_id=MISSING_MEMBER_ID,
        )

    assert exc.value.error_code == MemberErrorCode.DASHBOARD_MEMBERSHIP_NOT_FOUND
