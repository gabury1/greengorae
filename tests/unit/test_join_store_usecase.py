"""매장 합류 유스케이스 단위 테스트 — 연결 키 소비 + 세션 발급.

**왜 이 파일이 생겼나**(2026-08-02). 소비 규칙이 전에는 원자 `StoreInvitationRepository.redeem`
의 SELECT `WHERE` 절에 있었고, 그래서 그것을 재는 그물이 어댑터 단위 테스트와 실 DB 통합
테스트뿐이었다. 규칙이 위로 올라온 지금 **그 층에 그물이 없으면**, 엔티티 가드
(`ensure_usable`)를 지웠을 때 엔티티 테스트만 빨개지고 운영 경로는 조용히 통과한다.

2026-08-06 에 부여 갈래는 `MembershipGrantService.grant` 로 올라갔지만, 순서·조회·판정과
**트랜잭션 경계**는 다시 이 유스케이스가 쥔다. `_usecase()` 는 그 부여 서비스를 진짜로
세워 유스케이스에 물린다 — 재는 대상은 소비 경로의 순서와 경계 자체다.

그래서 이 파일이 재는 것은 "어느 SQL 이 나갔나" 가 아니라 **판정의 순서와 코드**다:
초대(폐기 → 사용 → 만료) → 매장 상태 → 회원 상태. 그 순서가 곧 에러 코드 계약이다.

NOTE 대역 `FakeStoreInvitationRepository.update` 는 **엔티티에 콜백을 실제로 먹인다.** 인자만
담아 두면 `StoreInvitation.use` 안의 `ensure_usable` 재확인이 한 번도 안 돌아, 그 가드를
지워도 이 파일이 초록이 된다(이 레포에서 실제로 두 번 난 사고의 모양).
"""

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from app.common.error import AppException, AuthErrorCode, MembershipErrorCode
from app.core.application.membership.join_store_usecase import JoinStoreUsecase
from app.core.ports.contracts.session import SessionTokens
from app.core.application.auth.result.session_result import SessionIssuedResult
from app.core.domain.models.member.enums.membership_status import MembershipStatus
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.member import Member
from app.core.domain.models.member.membership import Membership
from app.core.domain.models.member.store_invitation import StoreInvitation
from app.core.domain.models.store.enums.store_status import StoreStatus
from app.core.domain.models.store.store import Store
from app.core.domain.models.member.store_invitation import InviteCode
from app.core.domain.services.membership.membership_grant_service import MembershipGrantService

SECRET = "test-invite-secret"
NOW = datetime(2026, 7, 9, tzinfo=timezone.utc)
CODE = "ABCD1234"
JOIN_TOKEN = "join-store-token"
MEMBER_ID = UUID("33333333-3333-7333-8333-333333333333")
STORE_ID = UUID("22222222-2222-7222-8222-222222222222")


def _invitation(**overrides) -> StoreInvitation:
    fields = {
        "id": uuid4(),
        "store_id": STORE_ID,
        "code_hash": InviteCode(value=CODE).hashed(secret=SECRET),
        "invite_role": StoreRole.OWNER,
        "expires_at": NOW + timedelta(days=1),
        "created_at": NOW - timedelta(days=1),
    }
    fields.update(overrides)
    return StoreInvitation(**fields)


def _store(status: StoreStatus = StoreStatus.ACTIVE) -> Store:
    store = Store.register(name="카페 서늘", store_type="CAFE", address="서울시 강남구", now=NOW)
    store.id = STORE_ID
    store.status = status
    return store


def _member(status: str = "active", withdrawn_at=None) -> Member:
    member = Member.register(
        oauth_provider="kakao",
        oauth_subject="subject-1",
        name="회원",
        email="member@example.com",
        now=NOW,
    )
    member.id = MEMBER_ID
    member.status = status
    member.withdrawn_at = withdrawn_at
    return member


class FakeUnitOfWork:
    def __init__(self):
        self.entered = 0
        self.exited_with_exception = None
        self.open = False

    def __enter__(self):
        assert not self.open, "UnitOfWork 중첩 — 구현체는 RuntimeError 를 던진다"
        self.open = True
        self.entered += 1
        return self

    def __exit__(self, exc_type, exc, tb):
        self.open = False
        self.exited_with_exception = exc_type
        return None


class FakeStoreInvitationRepository:
    def __init__(self, invitation: StoreInvitation | None):
        self._invitation = invitation
        self.find_by_calls: list[str] = []
        self.updated: list[StoreInvitation] = []

    def find_by(self, *, code_hash):
        self.find_by_calls.append(code_hash)
        return self._invitation

    def update(self, invitation_id, mutate):
        assert self._invitation is not None and invitation_id == self._invitation.id
        # 대역이 콜백을 **실제로** 먹인다 — `use` 안의 `ensure_usable` 이 여기서 돈다.
        mutate(self._invitation)
        self.updated.append(self._invitation)
        return self._invitation


class FakeStoreRepository:
    def __init__(self, store):
        self._store = store

    def find(self, store_id):
        return self._store


class FakeMemberRepository:
    def __init__(self, member):
        self._member = member

    def find(self, member_id, *, for_update: bool = False):
        return self._member


class FakeMembershipRepository:
    """정본 3슬롯 대역 — `MembershipGrantService.grant` 를 **실제로 태운다**.

    2026-08-02 전에는 이 자리가 저장소 원자 `grant` 하나였고, 대역도 인자를 받아쓰기만
    했다. 그 원자가 걷히면서 조립(`find_by` → `create`/`update`)이 응용 헬퍼로, 다시
    2026-08-06 에 도메인 서비스로 올라갔으므로 대역도 세 슬롯을 갖는다 — **행을 실제로 들고 있어야** 신규·멱등·재활성 갈래가 갈린다.
    인자만 담아 두면 이 파일의 테스트가 조립을 하나도 안 재게 된다(이 레포에서 두 번 난 사고).
    """

    def __init__(self, existing: Membership | None = None):
        self.rows: dict = {existing.id: existing} if existing is not None else {}
        self.find_by_calls: list[tuple] = []
        self.created: list[Membership] = []
        self.updated: list[Membership] = []

    def find_by(self, *, member_id, store_id):
        self.find_by_calls.append((member_id, store_id))
        for row in self.rows.values():
            if row.member_id == member_id and row.store_id == store_id:
                return row
        return None

    def create(self, membership):
        self.created.append(membership)
        self.rows[membership.id] = membership
        return membership

    def update(self, *, member_id, membership_id, mutate):
        entity = self.rows[membership_id]
        mutate(entity)
        self.updated.append(entity)
        return entity


class FakeTokenVerifier:
    """가입 토큰 대역 — 위조·만료 판정은 어댑터 뒤 일이라 여기서 재지 않는다."""

    def __init__(self, member_id=MEMBER_ID):
        self.member_id = member_id
        self.calls = []

    def verify_join_store_token(self, token):
        self.calls.append(token)
        return type("Claims", (), {"member_id": self.member_id})()


class FakeSessionTokenService:
    """세션 발급 대역 — 발급 게이트는 `SessionTokenService` 단위 테스트가 잰다.

    여기서 재는 것은 **합류가 끝난 컨텍스트가 그대로 발급기에 넘어가는가** 하나다.
    """

    def __init__(self):
        self.calls = []

    def issue_session(self, context, *, now):
        self.calls.append((context, now))
        return SessionTokens(access_token="access", refresh_token="refresh")


def _usecase(*, invitation=None, store=None, member=None):
    """유스케이스를 실제 부여 서비스와 함께 세운다 — 대역으로 가르지 않는다.

    부여 규칙을 대역으로 바꾸면 신규·멱등·재활성 갈래가 전부 사라진다. 그래서 진짜
    `MembershipGrantService` 를 세우고 **저장소 네 개만** 대역으로 둔다.

    `uow` 는 유스케이스가 받는다. 아래 테스트들이 쥐고 있는 것은 이 소비 유스케이스가
    여는 경계다.
    """
    uow = FakeUnitOfWork()
    invitation_repo = FakeStoreInvitationRepository(invitation)
    membership_repo = FakeMembershipRepository()
    usecase = JoinStoreUsecase(
        invitation_repo,
        FakeStoreRepository(store),
        FakeMemberRepository(member),
        MembershipGrantService(membership_repo),
        uow,
        FakeTokenVerifier(),
        FakeSessionTokenService(),
        invite_code_hash_secret=SECRET,
        clock=lambda: NOW,
    )
    return usecase, invitation_repo, membership_repo, uow


def _run(usecase):
    return usecase.execute(join_store_token=JOIN_TOKEN, invite_code=CODE)


def test_happy_path_marks_used_grants_membership_and_returns_the_joined_store():
    invitation = _invitation()
    usecase, invitation_repo, membership_repo, uow = _usecase(
        invitation=invitation, store=_store(), member=_member()
    )

    redeemed = _run(usecase)

    # 원본 키가 아니라 **해시**로 찾는다 — 시크릿 지식이 포트 계약에 안 샌다.
    assert invitation_repo.find_by_calls == [InviteCode(value=CODE).hashed(secret=SECRET)]
    assert CODE not in invitation_repo.find_by_calls[0]
    # 소진 시각은 엔티티가 정한 앱 시계 값이다(구 SQL 은 `func.now()` 였다).
    assert invitation.used_at == NOW
    assert invitation_repo.updated == [invitation]
    # 소속 부여는 `MembershipGrantService.grant` 에 맡긴다 — 역할은
    # **초대가** 정한다. 여기 대역은 행을 실제로 들고 있으므로 "없어서 새로 만들었다"
    # 갈래를 탄 것이 `created` 로 보인다.
    assert membership_repo.find_by_calls == [(MEMBER_ID, STORE_ID)]
    assert membership_repo.updated == []
    assert [(m.member_id, m.store_id, m.store_role) for m in membership_repo.created] == [
        (MEMBER_ID, STORE_ID, StoreRole.OWNER)
    ]
    # 반환은 **이 유스케이스가 소유하는 결과**다(2026-08-06). 포트 계약 `SessionContextView` 를
    # 손으로 조립해 내던 자리라, 그 되돌아감을 여기서 잠근다.
    assert isinstance(redeemed, SessionIssuedResult)
    # 반환은 방금 읽은 매장·회원 + 방금 만든 소속으로 조립한다 — 재조회로 미루면 회원이
    # 여러 매장에 활성일 때 "어느 매장에 합류했나"가 흔들린다.
    assert redeemed.store_id == STORE_ID
    assert redeemed.member_id == MEMBER_ID
    assert redeemed.store_role == StoreRole.OWNER
    assert redeemed.membership_status == MembershipStatus.ACTIVE
    assert (redeemed.access_token, redeemed.refresh_token) == ("access", "refresh")
    # 소진 표시와 소속 부여가 한 트랜잭션이다.
    assert uow.entered == 1
    assert uow.exited_with_exception is None


def test_staff_invitation_grants_the_role_the_invitation_carries():
    invitation = _invitation(invite_role=StoreRole.STAFF)
    usecase, _repo, membership_repo, _uow = _usecase(
        invitation=invitation, store=_store(StoreStatus.ONBOARDING), member=_member()
    )

    redeemed = _run(usecase)

    assert membership_repo.created[0].store_role == StoreRole.STAFF
    assert redeemed.store_role == StoreRole.STAFF


def test_unknown_code_is_invalid():
    usecase, _repo, membership_repo, _uow = _usecase(invitation=None, store=_store(), member=_member())

    with pytest.raises(AppException) as exc_info:
        _run(usecase)

    assert exc_info.value.error_code == MembershipErrorCode.INVITE_INVALID
    assert (membership_repo.find_by_calls, membership_repo.created) == ([], [])


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"revoked_at": NOW - timedelta(hours=1)}, MembershipErrorCode.INVITE_REVOKED),
        ({"used_at": NOW - timedelta(hours=1)}, MembershipErrorCode.INVITE_ALREADY_USED),
        ({"expires_at": NOW}, MembershipErrorCode.INVITE_EXPIRED),
    ],
)
def test_invitation_state_decides_the_error_code(overrides, expected):
    """못 쓰는 이유마다 코드가 다르다 — 술어로 걸러 버리면 그 구별이 전부 "없는 초대"가 된다.

    만료 경계(`expires_at == now` 는 만료)도 여기서 함께 재진다 — 그 기준의 정본은
    `StoreInvitation.is_expired` 다.
    """
    invitation = _invitation(**overrides)
    usecase, _repo, membership_repo, uow = _usecase(invitation=invitation, store=_store(), member=_member())

    with pytest.raises(AppException) as exc_info:
        _run(usecase)

    assert exc_info.value.error_code == expected
    assert (membership_repo.find_by_calls, membership_repo.created) == ([], [])
    # 판정은 경계 **밖**이라 트랜잭션이 열리지도 않는다(2026-08-06 좁힘). 전에는 이 줄이
    # `exited_with_exception is AppException` 이었는데, 그건 "넓은 블록 안에서 던졌다"는
    # 뜻이라 롤백할 쓰기가 애초에 없었다는 사실을 오히려 가렸다.
    assert uow.entered == 0


def test_invitation_state_is_decided_before_the_store_and_member_state():
    """판정 **순서**가 곧 에러 코드 계약이다 — 초대 → 매장 → 회원.

    이 어서션이 소비 서비스의 `invitation.ensure_usable(now=now)` 한 줄을 잰다. 그 줄을 지워도
    `update` 안의 `use` 가 같은 코드를 던지므로 대부분의 케이스는 안 바뀌지만, **못 쓰는
    초대 + 못 쓰는 매장**이 겹치면 답이 바뀐다(폐기된 키인데 "활성 매장이 아닙니다"가 나간다).
    """
    usecase, _repo, _membership, _uow = _usecase(
        invitation=_invitation(revoked_at=NOW - timedelta(hours=1)),
        store=_store(StoreStatus.ARCHIVED),
        member=_member(status="suspended"),
    )

    with pytest.raises(AppException) as exc_info:
        _run(usecase)

    assert exc_info.value.error_code == MembershipErrorCode.INVITE_REVOKED


@pytest.mark.parametrize("status", [StoreStatus.INACTIVE, StoreStatus.ARCHIVED])
def test_store_must_be_connectable(status):
    """비운영 매장의 초대는 `STORE_NOT_ACTIVE` 로 접힌다 — **이 경로만의 코드**다.

    같은 조건(`StoreStatus.is_connectable`)이 발급 쪽에서는 `STORE_NOT_CONNECTABLE`,
    대시보드 소속 부여에서는 `MEMBERSHIP_CONFLICT` 다. 셋은 서로 다른 API 계약이라
    조건을 한 곳에 모아도 코드는 못 합친다 — 그 갈림을 잡는 그물이 여기다.
    2026-08-06 에 `member_service.ensure_invitation_store_active` 가 인라인되면서 그
    함수의 단위 테스트가 재던 것이 이 자리로 왔다(그쪽은 ARCHIVED 한 값만 쟀다).
    """
    usecase, repo, membership_repo, _uow = _usecase(
        invitation=_invitation(), store=_store(status), member=_member()
    )

    with pytest.raises(AppException) as exc_info:
        _run(usecase)

    assert exc_info.value.error_code == AuthErrorCode.STORE_NOT_ACTIVE
    # 매장 게이트가 소진 표시보다 **앞**이다 — 뒤면 못 쓰는 매장에서 키가 타 버린다.
    assert repo.updated == []
    assert (membership_repo.find_by_calls, membership_repo.created) == ([], [])


@pytest.mark.parametrize("status", [StoreStatus.ACTIVE, StoreStatus.ONBOARDING])
def test_a_connectable_store_lets_the_redeem_through(status):
    """게이트의 **통과 쪽** — 준비 중(ONBOARDING) 매장에서도 합류가 된다.

    이 값이 없으면 게이트를 `raise` 로 못 박아도(조건을 `False` 로 고정해도) 위
    `test_store_must_be_connectable` 은 그대로 초록이다. ONBOARDING 을 빼는 정책 변경이
    조용히 지나가면 **첫 점주가 매장에 합류할 수 없다** — 연결 키는 그 상태에서
    발급·소비되기 때문이다(`StoreStatus.is_connectable` docstring).
    """
    invitation = _invitation()
    usecase, repo, membership_repo, _uow = _usecase(
        invitation=invitation, store=_store(status), member=_member()
    )

    redeemed = _run(usecase)

    assert invitation.used_at == NOW
    assert repo.updated == [invitation]
    assert [(m.member_id, m.store_id) for m in membership_repo.created] == [(MEMBER_ID, STORE_ID)]
    assert redeemed.store_id == STORE_ID


@pytest.mark.parametrize(
    "member",
    [_member(status="suspended"), _member(withdrawn_at=NOW - timedelta(days=1))],
    ids=["suspended", "withdrawn"],
)
def test_member_must_be_usable(member):
    usecase, repo, membership_repo, _uow = _usecase(invitation=_invitation(), store=_store(), member=member)

    with pytest.raises(AppException) as exc_info:
        _run(usecase)

    assert exc_info.value.error_code == AuthErrorCode.MEMBER_NOT_ALLOWED
    assert repo.updated == []
    assert (membership_repo.find_by_calls, membership_repo.created) == ([], [])


def test_store_state_is_decided_before_the_member_state():
    """순서 계약의 **뒤쪽 경계** — 매장 → 회원.

    위 `test_invitation_state_is_decided_before_the_store_and_member_state` 는 초대까지
    나쁜 3중 불량이라 초대 vs {매장, 회원} 만 가른다. 매장과 회원 **사이**는 그 픽스처로는
    안 재진다 — 초대에서 이미 던지기 때문이다.

    그래서 여기는 **초대만 멀쩡하게** 두고 뒤 둘을 함께 나쁘게 만든다. 두 게이트의 순서를
    바꾸면 같은 요청이 `MEMBER_NOT_ALLOWED` 를 받는다. 둘 다 403 이라 상태코드로는
    안 걸리고, "매장 문제"와 "내 계정 문제"를 갈라 안내하는 클라이언트 갈래가 조용히
    뒤바뀐다.
    """
    usecase, repo, membership_repo, _uow = _usecase(
        invitation=_invitation(),
        store=_store(StoreStatus.ARCHIVED),
        member=_member(status="suspended"),
    )

    with pytest.raises(AppException) as exc_info:
        _run(usecase)

    assert exc_info.value.error_code == AuthErrorCode.STORE_NOT_ACTIVE
    # 두 게이트 다 소진 표시보다 앞이다 — 어느 쪽에서 걸리든 키가 타지 않는다.
    assert repo.updated == []
    assert (membership_repo.find_by_calls, membership_repo.created) == ([], [])


def test_missing_store_or_member_row_is_invalid_not_500():
    """FK 가 있어 도달은 사실상 없지만, 구 조인이 한쪽만 비어도 냈던 코드를 유지한다."""
    usecase, _repo, _membership, _uow = _usecase(invitation=_invitation(), store=None, member=_member())
    with pytest.raises(AppException) as exc_info:
        _run(usecase)
    assert exc_info.value.error_code == MembershipErrorCode.INVITE_INVALID

    usecase, _repo, _membership, _uow = _usecase(invitation=_invitation(), store=_store(), member=None)
    with pytest.raises(AppException) as exc_info:
        _run(usecase)
    assert exc_info.value.error_code == MembershipErrorCode.INVITE_INVALID
