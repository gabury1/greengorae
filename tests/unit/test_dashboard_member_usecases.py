"""회원·소속 유스케이스 단위 테스트.

2026-08-01 Member/Membership 전환으로 **더블이 셋으로 갈렸다.** 전에는 `FakeRepo` 하나가
회원 CRUD·소속 CRUD·목록 조회를 다 흉내 냈는데, 그건 포트가 채널(대시보드) 기준으로
묶여 있어서 가능했던 모양이다. 지금은 포트가 엔티티 기준이라 더블도 엔티티별이다:

    FakeMemberRepository       find / update            (정본 R·U)
    FakeMembershipRepository   grant / update / transfer_owner
    FakeAdminQueries           list_members / list_memberships / find_membership  (조회)

**더블 시그니처를 포트와 1:1로 맞춘다** — 포트 파라미터를 이름만 바꿔도 여기가 TypeError
로 빨개져, keyword 계약 드리프트를 유스케이스 테스트가 잡는다(구 파일의 규율 그대로).

U 슬롯이 `fields: dict` 대신 `mutate: Callable[[E], None]` 을 받게 되면서, "요청이 무엇을
바꾸려 했나"는 더 이상 호출 인자에 안 보인다. 그래서 더블이 **진짜 엔티티**를 들고
콜백을 실제로 먹인다 — 그래야 이메일 정규화 같은 매핑을 결과로 잴 수 있다.
"""

from datetime import datetime, timezone
from uuid import UUID

import pytest

from app.common.error import AppException, MemberErrorCode
from app.core.application.member import (
    GetMemberUsecase,
    ListMembersUsecase,
    SuspendMemberUsecase,
    UpdateMemberUsecase,
)
from app.core.application.membership.membership_projection import membership_projection
from app.core.application.membership import (
    ArchiveMembershipUsecase,
    CreateMembershipUsecase,
    ListMembershipsUsecase,
    TransferStoreOwnerUsecase,
    UpdateMembershipUsecase,
)
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.member import Member
from app.core.domain.models.member.membership import Membership
from app.core.ports.external.dashboard_auth import DashboardSession
from app.core.ports.contracts.member import (
    DashboardMember,
    DashboardMemberList,
    DashboardMembership,
)

MEMBER_ID = UUID("11111111-1111-7111-8111-111111111111")
OTHER_MEMBER_ID = UUID("22222222-2222-7222-8222-222222222222")
STORE_ID = UUID("33333333-3333-7333-8333-333333333333")
MEMBERSHIP_ID = UUID("44444444-4444-7444-8444-444444444444")
MISSING_MEMBER_ID = UUID("55555555-5555-7555-8555-555555555555")
MISSING_MEMBERSHIP_ID = UUID("66666666-6666-7666-8666-666666666666")
NOW = datetime(2026, 7, 9, tzinfo=timezone.utc)
# NOW 와 구분되는 과거 시각 — 전이가 `updated_at` 을 NOW 로 올리는지로 "콜백이 엔티티를
# 건드렸는가"를 재는 자리에서 쓴다.
EARLIER = datetime(2026, 7, 1, tzinfo=timezone.utc)


def clock() -> datetime:
    """시각 고정 — `utc_now` 를 monkeypatch 하지 않는다(clock 규약 §7)."""
    return NOW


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


def member_entity(*, member_id=MEMBER_ID, is_platform_admin=True) -> Member:
    """더블이 U 슬롯의 `mutate` 를 실제로 먹일 대상. 저장된 회원 한 행에 해당한다."""
    entity = Member.register(
        oauth_provider="google",
        oauth_subject="sub-1",
        name="Owner",
        email="owner@example.com",
        now=NOW,
    )
    entity.id = member_id
    entity.is_platform_admin = is_platform_admin
    return entity


def membership_entity(
    *, member_id=MEMBER_ID, membership_id=MEMBERSHIP_ID, role=StoreRole.MANAGER
) -> Membership:
    entity = Membership.grant(member_id=member_id, store_id=STORE_ID, role=role, now=NOW)
    entity.id = membership_id
    return entity


class FakeMemberRepository:
    """`MemberRepository` 정본 R·U 의 더블. 원자 `claim` 은 이 파일의 유스케이스가 안 쓴다."""

    def __init__(self, calls: list):
        self.calls = calls
        self.members = {MEMBER_ID: member_entity()}

    def find(self, member_id):
        self.calls.append(("find", member_id))
        return self.members.get(member_id)

    def update(self, member_id, mutate):
        self.calls.append(("update", member_id))
        entity = self.members.get(member_id)
        # U 는 대상 행을 잠그므로 부재가 곧 실패다 — 어댑터가 던지는 코드를 그대로 흉내 낸다.
        if entity is None:
            raise AppException(MemberErrorCode.DASHBOARD_USER_NOT_FOUND)
        mutate(entity)
        return entity


class FakeMembershipRepository:
    """`MembershipRepository` 의 더블 — 원자 둘 + 정본 U.

    쓰기는 `rows` 에 실제로 반영한다. 조회 더블이 같은 dict 를 보므로, "쓰기 뒤에 투영을
    다시 읽는다"는 실제 흐름이 그대로 재현된다 — 쓴 것과 다른 값을 응답에 실으면 빨개진다.
    """

    def __init__(self, calls: list, rows: dict):
        self.calls = calls
        self.rows = rows

    def grant(self, *, member_id, store_id, role, now):
        self.calls.append(("grant", {"member_id": member_id, "store_id": store_id, "role": role, "now": now}))
        entity = Membership.grant(member_id=member_id, store_id=store_id, role=role, now=now)
        self.rows[entity.id] = entity
        return entity

    def transfer_owner(self, *, store_id, member_id, now):
        self.calls.append(("transfer_owner", {"store_id": store_id, "member_id": member_id, "now": now}))
        entity = Membership.grant(member_id=member_id, store_id=store_id, role=StoreRole.OWNER, now=now)
        self.rows[entity.id] = entity
        return entity

    def update(self, membership_id, mutate, *, member_id):
        self.calls.append(("update", {"membership_id": membership_id, "member_id": member_id}))
        entity = self.rows.get(membership_id)
        if entity is None:
            raise AppException(MemberErrorCode.DASHBOARD_MEMBERSHIP_NOT_FOUND)
        mutate(entity)
        return entity


class FakeAdminQueries:
    """`AdminQueries` 조회 포트의 더블 — 매장을 조인한 투영 셋."""

    def __init__(self, calls: list, rows: dict):
        self.calls = calls
        self.rows = rows
        self.users = {MEMBER_ID: user()}

    def list_members(self, *, query=None, status=None, store_id=None, limit=50):
        self.calls.append(
            ("list_members", {"query": query, "status": status, "store_id": store_id, "limit": limit})
        )
        return DashboardMemberList(items=list(self.users.values()), total=len(self.users))

    def list_memberships(self, member_id):
        self.calls.append(("list_memberships", member_id))
        # None = 회원 자체가 없음. 빈 리스트(소속 없음)와 구분한다.
        if member_id not in self.users:
            return None
        return [membership(member_id=member_id)]

    def find_membership(self, membership_id):
        self.calls.append(("find_membership", membership_id))
        entity = self.rows.get(membership_id)
        if entity is None:
            return None
        # 매장 조인분(`store_name`·`store_status`)은 엔티티에 없어서 여기가 붙인다 —
        # 이 투영이 왜 정본이 아니라 조회 포트에 있는지가 그 사실이다.
        return membership(
            member_id=entity.member_id,
            membership_id=entity.id,
            role=entity.store_role.value,
            status=entity.status.value,
        )


class Fakes:
    """세 더블 묶음. `calls` 를 공유해 호출 순서를 한 리스트로 잰다."""

    def __init__(self):
        self.calls: list = []
        self.rows: dict = {MEMBERSHIP_ID: membership_entity()}
        self.members = FakeMemberRepository(self.calls)
        self.memberships = FakeMembershipRepository(self.calls, self.rows)
        self.queries = FakeAdminQueries(self.calls, self.rows)


def test_list_users_passes_filters_to_repository():
    fakes = Fakes()
    result = ListMembersUsecase(fakes.queries).execute(
        query="owner",
        status="active",
        store_id=STORE_ID,
        limit=20,
    )

    assert result.total == 1
    assert fakes.calls == [
        (
            "list_members",
            {"query": "owner", "status": "active", "store_id": STORE_ID, "limit": 20},
        )
    ]


def test_get_user_not_found_maps_to_dashboard_error():
    fakes = Fakes()
    with pytest.raises(AppException) as exc:
        GetMemberUsecase(fakes.members, fakes.queries).execute(OTHER_MEMBER_ID)

    assert exc.value.error_code == MemberErrorCode.DASHBOARD_USER_NOT_FOUND


def test_update_user_normalizes_email_before_the_entity_sees_it():
    """PATCH 경로도 정규화의 같은 소유자.

    U 가 콜백을 받게 되면서 "무엇을 보냈나"가 호출 인자에서 사라졌다 — 더블이 콜백을 실제
    엔티티에 먹여 **결과**로 잰다.
    """
    fakes = Fakes()

    result = UpdateMemberUsecase(fakes.members, fakes.queries, clock=clock).execute(
        MEMBER_ID,
        {"email": "  Bar@Y.COM  ", "name": "새이름"},
        ADMIN,
    )

    stored = fakes.members.members[MEMBER_ID]
    assert stored.email.value == "bar@y.com"
    assert stored.name == "새이름"
    assert result.email == "bar@y.com"


def test_update_user_without_email_leaves_the_stored_email_untouched():
    # email 키가 없으면 그 필드를 건드리지 않는다(PATCH 세만틱 보존).
    fakes = Fakes()

    UpdateMemberUsecase(fakes.members, fakes.queries, clock=clock).execute(
        MEMBER_ID, {"name": "새이름"}, ADMIN
    )

    stored = fakes.members.members[MEMBER_ID]
    assert stored.email.value == "owner@example.com"
    assert stored.name == "새이름"


def test_update_user_rejects_an_empty_payload_before_touching_the_repository():
    """빈 본문은 대상 행을 잠그기 **전에** 400 이다.

    구 어댑터가 락 앞에서 하던 검사다. 순서를 옮기면 없는 회원에 빈 본문을 보낼 때 400 이
    404 로 바뀐다.
    """
    fakes = Fakes()
    with pytest.raises(AppException) as exc:
        UpdateMemberUsecase(fakes.members, fakes.queries, clock=clock).execute(MEMBER_ID, {}, ADMIN)

    assert exc.value.error_code == MemberErrorCode.DASHBOARD_INVALID_USER_PAYLOAD
    assert fakes.calls == []


def test_update_user_blocks_self_platform_admin_demotion():
    fakes = Fakes()
    with pytest.raises(AppException) as exc:
        UpdateMemberUsecase(fakes.members, fakes.queries, clock=clock).execute(
            MEMBER_ID,
            {"is_platform_admin": False},
            ADMIN,
        )

    assert exc.value.error_code == MemberErrorCode.DASHBOARD_SELF_LOCKOUT_FORBIDDEN
    # 저장소에 닿기 전에 발동한다 — 자기잠금 시도가 매번 대상 행을 잠그지 않는다.
    assert fakes.calls == []


def test_update_user_blocks_self_suspend():
    fakes = Fakes()
    with pytest.raises(AppException) as exc:
        UpdateMemberUsecase(fakes.members, fakes.queries, clock=clock).execute(
            MEMBER_ID,
            {"status": "suspended"},
            ADMIN,
        )

    assert exc.value.error_code == MemberErrorCode.DASHBOARD_SELF_LOCKOUT_FORBIDDEN
    assert fakes.calls == []


def test_suspend_user_transitions_the_entity():
    """DELETE 경로는 저장소 슬롯을 새로 열지 않고 정본 U 에 전이 한 줄을 태운다."""
    fakes = Fakes()

    result = SuspendMemberUsecase(fakes.members, fakes.queries, clock=clock).execute(MEMBER_ID, ADMIN)

    assert fakes.members.members[MEMBER_ID].status.value == "suspended"
    assert result.status == "suspended"


def test_membership_usecases_map_not_found_errors():
    fakes = Fakes()

    with pytest.raises(AppException) as exc:
        ListMembershipsUsecase(fakes.queries).execute(MISSING_MEMBER_ID)
    assert exc.value.error_code == MemberErrorCode.DASHBOARD_USER_NOT_FOUND

    with pytest.raises(AppException) as exc:
        UpdateMembershipUsecase(fakes.memberships, fakes.queries, clock=clock).execute(
            member_id=MEMBER_ID,
            membership_id=MISSING_MEMBERSHIP_ID,
            fields={"store_role": "viewer"},
        )
    assert exc.value.error_code == MemberErrorCode.DASHBOARD_MEMBERSHIP_NOT_FOUND


def test_update_membership_rejects_an_empty_payload_before_touching_the_repository():
    fakes = Fakes()
    with pytest.raises(AppException) as exc:
        UpdateMembershipUsecase(fakes.memberships, fakes.queries, clock=clock).execute(
            member_id=MEMBER_ID, membership_id=MEMBERSHIP_ID, fields={}
        )

    assert exc.value.error_code == MemberErrorCode.DASHBOARD_INVALID_USER_PAYLOAD
    assert fakes.calls == []


def test_combined_patch_reactivates_before_changing_the_role():
    """보관된 소속에 `{store_role, status: active}` 를 함께 보내면 **둘 다** 반영된다.

    `Membership.change_role` 은 보관된 소속을 거부하므로 순서가 뒤집히면 이 요청이
    DASHBOARD_MEMBERSHIP_CONFLICT 로 떨어진다. 결합 PATCH 를 한 트랜잭션으로 남기는 것이
    U 슬롯을 연 이유고, 그 값은 순서가 지킨다.
    """
    fakes = Fakes()
    fakes.rows[MEMBERSHIP_ID].archive(now=NOW)

    UpdateMembershipUsecase(fakes.memberships, fakes.queries, clock=clock).execute(
        member_id=MEMBER_ID,
        membership_id=MEMBERSHIP_ID,
        fields={"store_role": "owner", "status": "active"},
    )

    stored = fakes.rows[MEMBERSHIP_ID]
    assert stored.is_active()
    assert stored.store_role is StoreRole.OWNER


def test_combined_patch_changes_the_role_before_archiving():
    """반대 방향(`{store_role, status: archived}`)도 둘 다 반영된다 — 보관이 마지막이다.

    보관을 먼저 하면 그 다음 역할 변경이 같은 이유로 거부된다. 구 구현은 두 컬럼을 한
    `.values()` 로 동시에 찍어 순서가 없었고, 이 배치가 그 결과를 그대로 낸다.
    """
    fakes = Fakes()

    UpdateMembershipUsecase(fakes.memberships, fakes.queries, clock=clock).execute(
        member_id=MEMBER_ID,
        membership_id=MEMBERSHIP_ID,
        fields={"store_role": "viewer", "status": "archived"},
    )

    stored = fakes.rows[MEMBERSHIP_ID]
    assert stored.store_role is StoreRole.VIEWER
    assert stored.status.value == "archived"


@pytest.mark.parametrize(
    ("seed_role", "fields", "expected_role"),
    [
        (StoreRole.STAFF, {"store_role": "manager"}, StoreRole.MANAGER),
        (StoreRole.OWNER, {"store_role": "manager"}, StoreRole.MANAGER),
        (StoreRole.OWNER, {"store_role": "staff"}, StoreRole.STAFF),
        (StoreRole.STAFF, {"store_role": "manager", "status": "archived"}, StoreRole.MANAGER),
    ],
)
def test_archived_membership_still_changes_the_role(seed_role, fields, expected_role):
    """보관된 소속의 역할 변경은 통과하고, **보관인 채로 남는다.**

    `change_role` 이 보관된 소속을 거부하므로 되살리기 게이트가 "요청이 활성화인가"만
    보면 이 네 조합이 DASHBOARD_MEMBERSHIP_CONFLICT 로 떨어진다 — 구현(화이트리스트
    UPDATE)에서는 200 이었다. ①의 임시 되살리기를 ③이 되돌린다.
    """
    fakes = Fakes()
    fakes.rows[MEMBERSHIP_ID] = membership_entity(role=seed_role)
    fakes.rows[MEMBERSHIP_ID].archive(now=NOW)

    result = UpdateMembershipUsecase(fakes.memberships, fakes.queries, clock=clock).execute(
        member_id=MEMBER_ID,
        membership_id=MEMBERSHIP_ID,
        fields=fields,
    )

    stored = fakes.rows[MEMBERSHIP_ID]
    assert stored.store_role is expected_role
    assert stored.status.value == "archived"
    assert (result.store_role, result.status) == (expected_role.value, "archived")


def test_archived_membership_without_a_role_change_stays_untouched():
    """보관된 소속에 보관을 다시 보내면 아무 전이도 안 일어난다 — 임시 되살리기도 없다.

    ①이 `role_changes` 없이도 돌면 되살리기가 U 의 저장 시점 불변식
    (`ensure_member_and_store_connectable`)을 깨우고, 연결 불가 매장의 보관된 소속에
    보내던 멱등 200 이 조용히 거절로 바뀐다.
    """
    fakes = Fakes()
    entity = fakes.rows[MEMBERSHIP_ID]
    # 세 전이 전부 `updated_at = now` 를 찍는다. 보관을 **NOW 아닌 시각**으로 미리 해 두면
    # 요청 뒤에도 그 시각이면 콜백이 엔티티를 한 번도 안 건드렸다는 뜻이다(임시 되살리기
    # 도 `reactivate`+`archive` 라 잡힌다). 저장된 행의 `updated_at` 은 어댑터가 DB 시계로
    # 덮으므로, 이 값이 재는 것은 **콜백이 전이를 불렀는가** 하나다.
    entity.archive(now=EARLIER)

    UpdateMembershipUsecase(fakes.memberships, fakes.queries, clock=clock).execute(
        member_id=MEMBER_ID,
        membership_id=MEMBERSHIP_ID,
        fields={"status": "archived"},
    )

    assert entity.updated_at == EARLIER
    assert entity.status.value == "archived"


def test_idempotent_patch_is_not_rejected():
    """이미 그 역할·상태인 소속에 같은 값을 보내도 200 이다 — 구 계약 보존.

    엔티티는 같은 값으로의 재전이를 `DASHBOARD_MEMBERSHIP_CONFLICT` 로 거부하지만, 구
    구현(화이트리스트 UPDATE)은 200 이었다. 리팩터가 응답 계약을 조용히 바꾸지 않는다 —
    엄격함을 켤지는 별건이다(Aircon 파일럿 판정 ⓐ와 같은 자리).
    """
    fakes = Fakes()

    result = UpdateMembershipUsecase(fakes.memberships, fakes.queries, clock=clock).execute(
        member_id=MEMBER_ID,
        membership_id=MEMBERSHIP_ID,
        fields={"store_role": "manager", "status": "active"},
    )

    assert result.store_role == "manager"
    assert result.status == "active"


def test_membership_mutations_delegate_to_repository():
    fakes = Fakes()

    created = CreateMembershipUsecase(fakes.memberships, fakes.queries, clock=clock).execute(
        member_id=MEMBER_ID,
        store_id=STORE_ID,
        store_role="manager",
    )
    UpdateMembershipUsecase(fakes.memberships, fakes.queries, clock=clock).execute(
        member_id=MEMBER_ID,
        membership_id=MEMBERSHIP_ID,
        fields={"store_role": "viewer"},
    )
    ArchiveMembershipUsecase(fakes.memberships, fakes.queries, clock=clock).execute(
        member_id=MEMBER_ID,
        membership_id=MEMBERSHIP_ID,
    )
    transferred = TransferStoreOwnerUsecase(fakes.memberships, fakes.queries, clock=clock).execute(
        store_id=STORE_ID, member_id=OTHER_MEMBER_ID
    )

    assert created.store_role == "manager"
    # 콜백이 실제로 엔티티를 전이시켰는지로 잰다 — no-op 이면 여기가 빨개진다.
    stored = fakes.rows[MEMBERSHIP_ID]
    assert stored.store_role is StoreRole.VIEWER
    assert stored.status.value == "archived"
    assert transferred.owner.store_role == "owner"
    assert transferred.previous_owner is None
    assert [call[0] for call in fakes.calls] == [
        "grant",
        "find_membership",
        "update",
        "find_membership",
        "update",
        "find_membership",
        "transfer_owner",
        "find_membership",
    ]


def test_update_user_missing_member_maps_to_not_found():
    """U 는 대상 행을 잠그므로 부재가 곧 실패다 — 저장소가 던지는 코드가 그대로 나간다.

    (구 계약은 `None` 반환이었고 유스케이스가 승격했다. 결과 코드는 같다.)
    """
    fakes = Fakes()
    with pytest.raises(AppException) as exc:
        UpdateMemberUsecase(fakes.members, fakes.queries, clock=clock).execute(
            MISSING_MEMBER_ID, {"name": "새이름"}, ADMIN
        )

    assert exc.value.error_code == MemberErrorCode.DASHBOARD_USER_NOT_FOUND


def test_membership_projection_maps_a_vanished_row_to_not_found():
    """쓰기 커밋과 투영 읽기 사이에 소속이 사라지면 타입 있는 404 다.

    투영이 **쓰기 트랜잭션 밖**이라 실제로 열려 있는 창이고, 그래서 `assert` 가 아니라
    `AppException` 이다(`-O` 로 사라지는 단언에 응답 계약을 맡기지 않는다). 네 유스케이스
    (부여·수정·보관·소유이관)가 이 한 함수를 공유하므로 여기 한 줄이 넷을 함께 잰다.
    """
    fakes = Fakes()

    with pytest.raises(AppException) as exc:
        membership_projection(fakes.queries, MISSING_MEMBERSHIP_ID)

    assert exc.value.error_code == MemberErrorCode.DASHBOARD_MEMBERSHIP_NOT_FOUND
