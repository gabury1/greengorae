"""회원·소속 유스케이스 단위 테스트.

2026-08-01 Member/Membership 전환으로 **더블이 셋으로 갈렸다.** 전에는 `FakeRepo` 하나가
회원 CRUD·소속 CRUD·목록 조회를 다 흉내 냈는데, 그건 포트가 채널(대시보드) 기준으로
묶여 있어서 가능했던 모양이다. 지금은 포트가 엔티티 기준이라 더블도 엔티티별이다:

    FakeMemberRepository       find / update                    (정본 R·U)
    FakeMembershipRepository   create / find_by / update        (정본 C·R·U)
    FakeMemberQueries          list_members                     (회원 조회)
    FakeMembershipQueries      list_memberships / find_membership  (소속 조회)
    FakeUnitOfWork             부여·owner 이전 조립의 트랜잭션 경계

2026-08-02 에 소속 저장소의 원자 둘(`grant`·`transfer_owner`)이 걷혔다. 그 조립은
응용 헬퍼로 올라갔고, 더블도 정본 슬롯 셋으로 바뀌었다. 2026-08-06 에 그 조립이 다시
`domain/services/membership/membership_grant_service.py` 로 올라가면서 **부여·owner 이전
유스케이스가 저장소 대신 그 서비스를 받는다** — `Fakes.grants` 가 진짜 서비스에 위 더블을
물린 것이라, 갈래(신규·멱등·재활성·승격)는 여전히 이 파일이 실제로 태운다.

**더블 시그니처를 포트와 1:1로 맞춘다** — 포트 파라미터를 이름만 바꿔도 여기가 TypeError
로 빨개져, keyword 계약 드리프트를 유스케이스 테스트가 잡는다(구 파일의 규율 그대로).

U 슬롯이 `fields: dict` 대신 `mutate: Callable[[E], None]` 을 받게 되면서, "요청이 무엇을
바꾸려 했나"는 더 이상 호출 인자에 안 보인다. 그래서 더블이 **진짜 엔티티**를 들고
콜백을 실제로 먹인다 — 그래야 이메일 정규화 같은 매핑을 결과로 잴 수 있다.
"""

from datetime import datetime, timezone
from uuid import UUID

import pytest

from app.common.error import AppException, MemberErrorCode, MembershipErrorCode
from app.core.application.member import (
    GetMemberUsecase,
    ListMembersUsecase,
    SuspendMemberUsecase,
    UpdateMemberUsecase,
)
from app.core.application.membership import (
    ArchiveMembershipUsecase,
    CreateMembershipUsecase,
    ListMembershipsUsecase,
    TransferStoreOwnerUsecase,
    UpdateMembershipUsecase,
)
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.member import Member, MemberStatus
from app.core.domain.models.member.membership import Membership
from app.core.domain.services.membership.membership_grant_service import MembershipGrantService
from app.core.ports.external.dashboard_auth import DashboardSession
from app.core.application.member.result.member_detail_result import MemberDetailResult
from app.core.ports.contracts.member import MemberListView, MemberView
from app.core.ports.contracts.membership import MembershipView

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
) -> MembershipView:
    return MembershipView(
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


def user(*, member_id=MEMBER_ID, is_platform_admin=True) -> MemberDetailResult:
    return MemberDetailResult(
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

    def find(self, member_id, *, for_update: bool = False):
        self.calls.append(("find", member_id))
        return self.members.get(member_id)

    def update(self, member_id, mutate):
        self.calls.append(("update", member_id))
        entity = self.members.get(member_id)
        # U 는 대상 행을 잠그므로 부재가 곧 실패다 — 어댑터가 던지는 코드를 그대로 흉내 낸다.
        if entity is None:
            raise AppException(MemberErrorCode.MEMBER_NOT_FOUND)
        mutate(entity)
        return entity


class FakeUnitOfWork:
    """`UnitOfWork` 의 더블 — **중첩 거절**과 열림/커밋 흔적을 잰다.

    커밋·롤백의 실제 효과는 DB 가 있어야 재므로 흉내 내지 않는다. 대신 중첩 거절은 그대로
    재현한다: 실물은 `with` 두 겹에서 RuntimeError 로 죽는데, 대역이 그것을 허용하면
    "조립이 이미 연 UoW 를 유스케이스가 한 번 더 연다" 는 사고가 단위에서 초록이 된다
    (대역이 검사기의 사정거리를 줄이는 자리).
    """

    def __init__(self, calls: list):
        self.calls = calls
        self.depth = 0
        self.commits = 0

    def __enter__(self):
        if self.depth:
            raise RuntimeError("UnitOfWork 가 이미 열려 있다 — 중첩은 허용하지 않는다")
        self.depth += 1
        self.calls.append(("uow_enter", None))
        return self

    def __exit__(self, exc_type, exc, tb):
        self.depth -= 1
        if exc_type is None:
            self.commits += 1
            self.calls.append(("uow_commit", None))
        else:
            self.calls.append(("uow_rollback", None))
        return None


class FakeMembershipRepository:
    """`MembershipRepository` 의 더블 — 정본 C·R·U.

    쓰기는 `rows` 에 실제로 반영한다. 조회 더블이 같은 dict 를 보므로, "쓰기 뒤에 투영을
    다시 읽는다"는 실제 흐름이 그대로 재현된다 — 쓴 것과 다른 값을 응답에 실으면 빨개진다.

    `find_by` 는 `(member_id, store_id)` 로 **실제로 훑고**, `create` 는 그 쌍의
    `uq_memberships_member_id_store_id` 위반을 어댑터와 같은 코드로 옮긴다. 대역이 그냥
    받아 주면 "보관된 행이 있는데 두 번째 행을 만든다" 는 조립 사고가 여기서 안 걸린다.
    """

    def __init__(self, calls: list, rows: dict):
        self.calls = calls
        self.rows = rows

    def _locate(self, member_id, store_id):
        for entity in self.rows.values():
            if entity.member_id == member_id and entity.store_id == store_id:
                return entity
        return None

    def create(self, membership):
        self.calls.append(
            (
                "create",
                {
                    "membership_id": membership.id,
                    "member_id": membership.member_id,
                    "store_id": membership.store_id,
                    "role": membership.store_role,
                    "status": membership.status,
                },
            )
        )
        if self._locate(membership.member_id, membership.store_id) is not None:
            raise AppException(MembershipErrorCode.MEMBERSHIP_CONFLICT)
        self.rows[membership.id] = membership
        return membership

    def find_by(self, *, member_id, store_id, for_update: bool = False):
        # `for_update` 는 읽는 방식만 정한다 — 대역에는 잠글 행이 없으니 결과가 안 갈린다.
        # 그래도 받아 두는 이유는 이 파일의 규율("더블 시그니처를 포트와 1:1로 맞춘다")이고,
        # 켜는 호출부가 생기면 여기가 TypeError 없이 그대로 통과해야 한다.
        self.calls.append(("find_by", {"member_id": member_id, "store_id": store_id}))
        return self._locate(member_id, store_id)

    def update(self, *, member_id, membership_id, mutate):
        self.calls.append(("update", {"membership_id": membership_id, "member_id": member_id}))
        entity = self.rows.get(membership_id)
        if entity is None:
            raise AppException(MembershipErrorCode.MEMBERSHIP_NOT_FOUND)
        mutate(entity)
        return entity


class FakeMemberQueries:
    """`MemberQueries` 조회 포트의 더블 — 회원 목록 투영 하나."""

    def __init__(self, calls: list, users: dict):
        self.calls = calls
        self.users = users

    def list_members(self, *, query=None, phone_query=None, status=None, store_id=None, limit=50):
        self.calls.append(
            (
                "list_members",
                {
                    "query": query,
                    "phone_query": phone_query,
                    "status": status,
                    "store_id": store_id,
                    "limit": limit,
                },
            )
        )
        # 어댑터와 같은 모양으로 **View** 를 돌려준다 — Result 로 옮기는 일은 유스케이스 몫이다.
        # 더블이 Result 를 바로 주면 그 매핑이 테스트에서 통째로 빠진다.
        return MemberListView(
            items=[
                MemberView(member=entity, memberships=[membership(member_id=entity.id)])
                for entity in self.users.values()
            ],
            total=len(self.users),
        )


class FakeMembershipQueries:
    """`MembershipQueries` 조회 포트의 더블 — 매장을 조인한 소속 투영 둘."""

    def __init__(self, calls: list, rows: dict, users: dict):
        self.calls = calls
        self.rows = rows
        self.users = users

    def list_memberships(self, member_id):
        self.calls.append(("list_memberships", member_id))
        # 존재 판정을 하지 않는다 — 없는 회원도 빈 리스트다(2026-08-04 계약 변경).
        # 404 를 가르는 것은 정본 `MemberRepository.find` 를 부르는 유스케이스 몫이다.
        if member_id not in self.users:
            return []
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
        # 부여·승격 유스케이스는 저장소를 직접 안 받는다 — 규칙을 쥔 도메인 서비스를
        # 받는다(2026-08-06). 서비스는 **진짜 것**을 세운다: 여기를 더블로 바꾸면
        # 신규·멱등·재활성·승격 갈래를 이 파일이 하나도 안 재게 된다.
        self.grants = MembershipGrantService(self.memberships)
        self.users = {MEMBER_ID: member_entity()}
        # 조회 더블도 포트를 따라 갈린다(2026-08-04) — 한 더블이 둘을 겸하면 어느 포트가
        # 무엇을 지는지가 테스트에서 다시 뭉개진다.
        self.member_queries = FakeMemberQueries(self.calls, self.users)
        self.queries = FakeMembershipQueries(self.calls, self.rows, self.users)
        self.uow = FakeUnitOfWork(self.calls)


def test_list_users_passes_filters_to_repository():
    fakes = Fakes()
    result = ListMembersUsecase(fakes.member_queries).execute(
        query="owner",
        status="active",
        store_id=STORE_ID,
        limit=20,
    )

    assert result.total == 1
    assert fakes.calls == [
        (
            "list_members",
            {
                "query": "owner",
                # 이름 검색어는 `Phone` 값객체가 거절한다 — 전화번호 항이 안 걸린다.
                "phone_query": None,
                "status": "active",
                "store_id": STORE_ID,
                "limit": 20,
            },
        )
    ]


def test_list_users_folds_a_phone_shaped_query_with_the_value_object():
    """전화번호로 읽히는 검색어는 값객체 표기로 접어 함께 넘긴다.

    사용자는 `010-5555-1996` 처럼 치는데 저장은 숫자만이라, 접지 않으면 자기 눈에 보이는
    번호로 못 찾는다. **정규화의 소유자는 `Phone` 하나여야 하므로** 유스케이스가 값객체로
    접고, SQL 은 컬럼을 건드리지 않는다.
    """
    fakes = Fakes()

    ListMembersUsecase(fakes.member_queries).execute(query="010-5555-1996")

    assert fakes.calls[0][1]["query"] == "010-5555-1996"  # 이름·이메일 항은 원문 그대로
    assert fakes.calls[0][1]["phone_query"] == "01055551996"


def test_get_user_not_found_maps_to_dashboard_error():
    fakes = Fakes()
    with pytest.raises(AppException) as exc:
        GetMemberUsecase(fakes.members, fakes.queries).execute(member_id=OTHER_MEMBER_ID)

    assert exc.value.error_code == MemberErrorCode.MEMBER_NOT_FOUND


def test_update_user_stores_the_email_normalized_by_the_value_object():
    """저장된 이메일은 정규화돼 있다 — 그 일을 하는 것은 `Email` 값객체다.

    NOTE 이 테스트의 옛 이름은 `..._normalizes_email_before_the_entity_sees_it` 이었는데,
    **유즈케이스의 정규화를 잰 적이 없다.** 그 줄(`normalize_email`)을 지워도 값객체가 같은
    일을 해서 초록이었다 — 이름이 없는 그물을 있다고 말하고 있었다(2026-08-04 에 걷었다).

    U 가 콜백을 받게 되면서 "무엇을 보냈나"가 호출 인자에서 사라졌다 — 더블이 콜백을 실제
    엔티티에 먹여 **결과**로 잰다.
    """
    fakes = Fakes()

    result = UpdateMemberUsecase(fakes.members, fakes.queries, clock=clock).execute(
        member_id=MEMBER_ID, admin=ADMIN, email="  Bar@Y.COM  ", name="새이름"
    )

    stored = fakes.members.members[MEMBER_ID]
    assert stored.email.value == "bar@y.com"
    assert stored.name == "새이름"
    assert result.email == "bar@y.com"


def test_update_user_refuses_a_status_with_no_transition():
    """갈 수 있는 전이가 아닌 상태값은 거절한다 — 200 무변경으로 답하지 않는다.

    `MemberStatus` 에는 있으나 가는 길이 없는 `withdrawn` 이 그 값이다(탈퇴 엔드포인트가
    없어 전이 메서드를 걷었다). 응용 층이 갈래를 들고 있던 시절엔 아무 전이도 안 부른 채
    `touched=True` 로 넘어가 **요청이 받아들여진 척하고 아무 일도 안 났다.** 판정은 이제
    `Member._transition_to` 가 진다.
    """
    fakes = Fakes()

    with pytest.raises(AppException) as exc_info:
        UpdateMemberUsecase(fakes.members, fakes.queries, clock=clock).execute(
            member_id=MEMBER_ID, admin=ADMIN, status="withdrawn"
        )

    assert exc_info.value.error_code == MemberErrorCode.MEMBER_STATUS_TRANSITION_FORBIDDEN
    assert fakes.members.members[MEMBER_ID].status == "active"


def test_the_request_dto_admits_exactly_the_statuses_the_mutation_can_apply():
    """DTO 가 통과시키는 상태값 = 요청→엔티티 매핑이 갈래를 가진 값. 두 벌이 갈리는 것을 막는다.

    DTO 의 Literal 은 `MemberStatus` 파생이 아니라 손으로 베낀 값이다. 파생으로 바꾸면
    `withdrawn` 까지 열려 버리므로(그 전이는 없다) 베낀 채로 두고, **대신 여기서 묶는다.**
    """
    from typing import get_args

    from app.core.adapters.inbound.dto.dashboard_request import SettableMemberStatus

    assert set(get_args(SettableMemberStatus)) == {
        MemberStatus.ACTIVE.value,
        MemberStatus.SUSPENDED.value,
    }


def test_omitting_phone_and_sending_null_are_different_things():
    """`{"phone": null}` 은 **지움**이고, 키를 안 보낸 것은 "안 바꿈"이다.

    NOTE 이 구분은 라우터(`exclude_unset`) → 유스케이스(기본값 `NOT_SENT`) → 엔티티까지
    **세 층을 관통해야** 산다. 중간 한 층이라도 기본값을 `None` 으로 두면 거기서 두 뜻이
    합쳐지고, 그 뒤로는 아무도 되살릴 수 없다 — 지우기가 거부도 반영도 아닌 조용한
    no-op 이 되어 화면은 지운 줄 알고 200 을 받는다.

    같은 것을 통합 테스트(`test_patch_phone_null_actually_clears_the_column`)도 재지만
    그쪽은 DB 가 있어야 돈다. 유스케이스 인자가 dict 에서 풀린 2026-08-04 에 이 이음매가
    단위로 내려왔다.
    """
    fakes = Fakes()
    fakes.members.members[MEMBER_ID].phone = "010-1234-5678"

    UpdateMemberUsecase(fakes.members, fakes.queries, clock=clock).execute(
        member_id=MEMBER_ID, admin=ADMIN, name="새이름"
    )
    assert fakes.members.members[MEMBER_ID].phone.value == "01012345678"  # 안 보냈다 → 그대로

    UpdateMemberUsecase(fakes.members, fakes.queries, clock=clock).execute(
        member_id=MEMBER_ID, admin=ADMIN, phone=None
    )
    assert fakes.members.members[MEMBER_ID].phone is None  # null 을 보냈다 → 지움


def test_update_user_without_email_leaves_the_stored_email_untouched():
    # email 키가 없으면 그 필드를 건드리지 않는다(PATCH 세만틱 보존).
    fakes = Fakes()

    UpdateMemberUsecase(fakes.members, fakes.queries, clock=clock).execute(
        member_id=MEMBER_ID, admin=ADMIN, name="새이름"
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
        UpdateMemberUsecase(fakes.members, fakes.queries, clock=clock).execute(
            member_id=MEMBER_ID, admin=ADMIN
        )

    assert exc.value.error_code == MemberErrorCode.INVALID_MEMBER_PAYLOAD
    assert fakes.calls == []


def test_update_user_blocks_self_platform_admin_demotion():
    fakes = Fakes()
    with pytest.raises(AppException) as exc:
        UpdateMemberUsecase(fakes.members, fakes.queries, clock=clock).execute(
            member_id=MEMBER_ID, admin=ADMIN, is_platform_admin=False
        )

    assert exc.value.error_code == MemberErrorCode.SELF_LOCKOUT_FORBIDDEN
    # 저장소에 닿기 전에 발동한다 — 자기잠금 시도가 매번 대상 행을 잠그지 않는다.
    assert fakes.calls == []


def test_update_user_blocks_self_suspend():
    fakes = Fakes()
    with pytest.raises(AppException) as exc:
        UpdateMemberUsecase(fakes.members, fakes.queries, clock=clock).execute(
            member_id=MEMBER_ID, admin=ADMIN, status="suspended"
        )

    assert exc.value.error_code == MemberErrorCode.SELF_LOCKOUT_FORBIDDEN
    assert fakes.calls == []


def test_suspend_user_transitions_the_entity():
    """DELETE 경로는 저장소 슬롯을 새로 열지 않고 정본 U 에 전이 한 줄을 태운다."""
    fakes = Fakes()

    result = SuspendMemberUsecase(fakes.members, fakes.queries, clock=clock).execute(member_id=MEMBER_ID)

    assert fakes.members.members[MEMBER_ID].status.value == "suspended"
    assert result.status == "suspended"


def test_membership_usecases_map_not_found_errors():
    fakes = Fakes()

    with pytest.raises(AppException) as exc:
        ListMembershipsUsecase(fakes.members, fakes.queries).execute(member_id=MISSING_MEMBER_ID)
    assert exc.value.error_code == MemberErrorCode.MEMBER_NOT_FOUND

    with pytest.raises(AppException) as exc:
        UpdateMembershipUsecase(fakes.memberships, fakes.queries, clock=clock).execute(
            member_id=MEMBER_ID,
            membership_id=MISSING_MEMBERSHIP_ID,
            fields={"store_role": "viewer"},
        )
    assert exc.value.error_code == MembershipErrorCode.MEMBERSHIP_NOT_FOUND


def test_update_membership_rejects_an_empty_payload_before_touching_the_repository():
    fakes = Fakes()
    with pytest.raises(AppException) as exc:
        UpdateMembershipUsecase(fakes.memberships, fakes.queries, clock=clock).execute(
            member_id=MEMBER_ID, membership_id=MEMBERSHIP_ID, fields={}
        )

    assert exc.value.error_code == MemberErrorCode.INVALID_MEMBER_PAYLOAD
    assert fakes.calls == []


def test_combined_patch_reactivates_before_changing_the_role():
    """보관된 소속에 `{store_role, status: active}` 를 함께 보내면 **둘 다** 반영된다.

    `Membership.change_role` 은 보관된 소속을 거부하므로 순서가 뒤집히면 이 요청이
    MEMBERSHIP_CONFLICT 로 떨어진다. 결합 PATCH 를 한 트랜잭션으로 남기는 것이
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
    보면 이 네 조합이 MEMBERSHIP_CONFLICT 로 떨어진다 — 구현(화이트리스트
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

    엔티티는 같은 값으로의 재전이를 `MEMBERSHIP_CONFLICT` 로 거부하지만, 구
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


def test_membership_writes_delegate_to_repository():
    """네 유스케이스가 각각 어느 슬롯을 타는지 — 호출 순서 자체가 계약이다.

    부여만 `with uow:` 안에서 `find_by` 뒤에 C 나 U 를 붙인다. 수정·보관은 U 한 번이라
    UoW 를 안 열고, **owner 이전도 2026-08-06 부터 안 연다** — 승격도 쓰기가 하나라 묶을
    것이 없다(그 유스케이스 모듈 NOTE). 그래서 마지막 네 줄에 `uow_*` 가 없다.
    투영 읽기는 늘 쓰기 **뒤**다 — 조회 포트가 자기 세션을 열어 합류하지 않으므로 순서가
    뒤집히면 방금 쓴 행이 안 보인다.
    """
    fakes = Fakes()

    created = CreateMembershipUsecase(fakes.grants, fakes.queries, clock=clock).execute(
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
    transferred = TransferStoreOwnerUsecase(fakes.grants, fakes.queries, clock=clock).execute(
        store_id=STORE_ID, member_id=OTHER_MEMBER_ID
    )

    # 첫 부여는 같은 (회원, 매장) 에 이미 활성 소속이 있어 **멱등 반환**이다(쓰기 없음).
    assert created.store_role == "manager"
    # 콜백이 실제로 엔티티를 전이시켰는지로 잰다 — no-op 이면 여기가 빨개진다.
    stored = fakes.rows[MEMBERSHIP_ID]
    assert stored.store_role is StoreRole.VIEWER
    assert stored.status.value == "archived"
    assert transferred.owner.store_role == "owner"
    assert transferred.previous_owner is None
    # 넷 다 경계를 안 연다 — 각자 쓰기가 하나뿐이라 갈릴 것이 없다(2026-08-06).
    assert [call[0] for call in fakes.calls] == [
        "find_by",
        "find_membership",
        "update",
        "find_membership",
        "update",
        "find_membership",
        # owner 이전 — 경계 없이 `find_by` → `create` 하나다.
        "find_by",
        "create",
        "find_membership",
    ]


def test_grant_builds_the_entity_and_hands_it_to_create():
    """신규 갈래 — **유스케이스가 엔티티를 세워 C 에 넘긴다.**

    2026-08-02 전에는 어댑터가 `Membership.grant` 팩토리를 직접 불렀다. 그 자리를 되돌리면
    (`create` 가 스칼라를 받게 하면) 여기가 빨개진다 — 대역이 받은 것이 엔티티인지, 그
    엔티티의 상태·역할이 팩토리가 정한 값인지를 함께 잰다.
    """
    fakes = Fakes()
    other_store = UUID("77777777-7777-7777-8777-777777777777")

    result = CreateMembershipUsecase(fakes.grants, fakes.queries, clock=clock).execute(
        member_id=MEMBER_ID, store_id=other_store, store_role="viewer"
    )

    created = next(payload for name, payload in fakes.calls if name == "create")
    assert created["role"] is StoreRole.VIEWER
    assert created["status"].value == "active"
    assert created["store_id"] == other_store
    assert result.store_role == "viewer"
    # 경계를 안 연다 — 쓰기가 `create` 하나뿐이라 갈릴 것이 없다(2026-08-06).
    assert fakes.uow.commits == 0


def test_grant_with_a_different_role_on_an_active_membership_overwrites_it():
    """멱등 갈래의 반대편 — 활성 소속에 다른 역할을 부여하면 **덮어쓴다**.

    2026-08-06 까지 여기가 `ACTIVE_MEMBERSHIP_ROLE_CONFLICT` 로 거절했다(백로그 Q ·
    `MembershipGrantService.grant` 의 TODO). 지금은 `_reach` 가 역할을 옮긴다.

    **`update` 를 타는지**를 잰다 — `create` 를 타면 (회원, 매장) 유니크에 걸릴 것이고,
    아무것도 안 타면 멱등 갈래가 잘못 넓어진 것이다.
    """
    fakes = Fakes()

    CreateMembershipUsecase(fakes.grants, fakes.queries, clock=clock).execute(
        member_id=MEMBER_ID, store_id=STORE_ID, store_role="owner"
    )

    assert [name for name, _ in fakes.calls if name in {"create", "update"}] == ["update"]
    # 경계는 정상 종료로 닫힌다. 열어 둔 채 새면 다음 요청이 중첩으로 죽는다.
    assert fakes.uow.depth == 0


def test_grant_reactivates_an_archived_membership_and_moves_the_role():
    """재활성 갈래 — 보관된 행을 되살리고 역할까지 옮긴다. **행은 그대로다.**

    전이 순서가 계약이다: `change_role` 은 보관된 소속을 거부하므로 되살리기가 먼저다.
    순서를 뒤집으면 여기가 `MEMBERSHIP_CONFLICT` 로 빨개진다.
    """
    fakes = Fakes()
    fakes.rows[MEMBERSHIP_ID].archive(now=EARLIER)

    result = CreateMembershipUsecase(fakes.grants, fakes.queries, clock=clock).execute(
        member_id=MEMBER_ID, store_id=STORE_ID, store_role="viewer"
    )

    stored = fakes.rows[MEMBERSHIP_ID]
    assert stored.status.value == "active"
    assert stored.store_role is StoreRole.VIEWER
    assert result.id == MEMBERSHIP_ID
    # 새 행을 만들지 않았다 — 만들었으면 실 DB 에서 유니크에 부딪힌다.
    assert [name for name, _ in fakes.calls if name == "create"] == []


def test_transfer_owner_promotes_without_touching_the_other_owner():
    """승격 갈래 — 지금 무슨 역할이든 owner 로 올린다(멱등 거절이 아니다)."""
    fakes = Fakes()

    result = TransferStoreOwnerUsecase(fakes.grants, fakes.queries, clock=clock).execute(
        store_id=STORE_ID, member_id=MEMBER_ID
    )

    assert fakes.rows[MEMBERSHIP_ID].store_role is StoreRole.OWNER
    assert result.owner.store_role == "owner"
    assert result.previous_owner is None


def test_transfer_owner_still_writes_when_the_target_is_already_the_owner():
    """구 계약 보존 — 이미 owner·active 여도 U 슬롯을 탄다.

    구 `transfer_store_owner` 는 전이가 하나도 안 일어나도 UPDATE 를 발행해 `updated_at` 을
    올렸다. 조립이 "바뀔 게 없으면 건너뛴다"로 바뀌면 그 계약이 조용히 사라지므로 여기서
    U 호출 자체를 잰다(값이 아니라 호출이 계약인 자리다).
    """
    fakes = Fakes()
    fakes.rows[MEMBERSHIP_ID].change_role(StoreRole.OWNER, now=EARLIER)

    TransferStoreOwnerUsecase(fakes.grants, fakes.queries, clock=clock).execute(
        store_id=STORE_ID, member_id=MEMBER_ID
    )

    assert [name for name, _ in fakes.calls if name == "update"] == ["update"]


def test_update_user_missing_member_maps_to_not_found():
    """U 는 대상 행을 잠그므로 부재가 곧 실패다 — 저장소가 던지는 코드가 그대로 나간다.

    (구 계약은 `None` 반환이었고 유스케이스가 승격했다. 결과 코드는 같다.)
    """
    fakes = Fakes()
    with pytest.raises(AppException) as exc:
        UpdateMemberUsecase(fakes.members, fakes.queries, clock=clock).execute(
            member_id=MISSING_MEMBER_ID, admin=ADMIN, name="새이름"
        )

    assert exc.value.error_code == MemberErrorCode.MEMBER_NOT_FOUND


def test_membership_projection_maps_a_vanished_row_to_not_found():
    """쓰기 커밋과 투영 읽기 사이에 소속이 사라지면 타입 있는 404 다.

    투영이 **쓰기 트랜잭션 밖**이라 실제로 열려 있는 창이고, 그래서 `assert` 가 아니라
    `AppException` 이다(`-O` 로 사라지는 단언에 응답 계약을 맡기지 않는다).

    NOTE 2026-08-07 까지 네 유스케이스가 `read_membership` 헬퍼를 공유해 이 한 줄이 넷을
    함께 쟀다. 그 3줄 래퍼를 인라인하면서 각자 지게 됐고, 그래서 넷을 다 태운다 —
    한 곳만 재면 나머지 셋에서 이 창이 조용히 열린다.
    """

    # 쓰기 슬롯은 성공하고 그 뒤 투영만 비는 상태를 만든다 — 대역이 `rows` 로 답하므로
    # 쓰기가 담아 둔 행을 걷으면 "커밋과 읽기 사이에 사라졌다" 가 된다.
    class _VanishingQueries:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def find_membership(self, membership_id):
            return None

    fakes = Fakes()
    fakes.queries = _VanishingQueries(fakes.queries)

    for run in (
        lambda: CreateMembershipUsecase(fakes.grants, fakes.queries, clock=clock).execute(
            member_id=MEMBER_ID, store_id=STORE_ID, store_role="staff"
        ),
        lambda: UpdateMembershipUsecase(fakes.memberships, fakes.queries, clock=clock).execute(
            member_id=MEMBER_ID, membership_id=MEMBERSHIP_ID, fields={"store_role": "manager"}
        ),
        lambda: ArchiveMembershipUsecase(fakes.memberships, fakes.queries, clock=clock).execute(
            member_id=MEMBER_ID, membership_id=MEMBERSHIP_ID
        ),
        lambda: TransferStoreOwnerUsecase(fakes.grants, fakes.queries, clock=clock).execute(
            store_id=STORE_ID, member_id=MEMBER_ID
        ),
    ):
        with pytest.raises(AppException) as exc:
            run()
        assert exc.value.error_code == MembershipErrorCode.MEMBERSHIP_NOT_FOUND
