"""연결 키 발급·폐기 유스케이스 단위 테스트.

**2026-08-02 전환으로 조율이 여기로 왔다.** 전에는 원자 `StoreInvitationRepository.issue`
가 "매장 상태 판정 + 쿨다운 + 선행 폐기 + INSERT" 를, `revoke` 가 "매장 존재 판정 + 조건부
UPDATE" 를 어댑터 SQL 로 지고 있었다. 이제 usecase 가 `UnitOfWork` 로 묶고, 판정은 도메인이
진다. 그래서 이 파일이 재는 것이 늘었다:

  · 발급 — 해시 짝 · 매장 상태 게이트 · **선행 열린 초대 폐기가 create 보다 먼저** ·
    만료 여부와 무관하게 걷는다는 것(부분 UNIQUE 슬롯을 비워야 하므로) · UoW 로 묶인다는 것.
  · 폐기 — 매장 부재 404 · **만료된 열린 초대는 안 센다** · `revoked_count` 가 무엇을 세는가.

NOTE 대역 `FakeStoreInvitationRepository.update` 는 **콜백을 엔티티에 실제로 먹인다.** 인자만
담아 두면 `StoreInvitation.revoke` 의 멱등 가드가 여기서 한 번도 안 돌아, 그 가드를 지워도
이 파일이 초록이 된다(이 레포에서 실제로 두 번 난 사고의 모양).
"""

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from app.common.error import AppException, MembershipErrorCode, StoreErrorCode
from app.core.application.membership.create_store_invitation_usecase import (
    CreateStoreInvitationUsecase,
)

from app.core.domain.services.membership.store_invitation_issue_service import (
    StoreInvitationIssueService,
)
from app.core.application.membership.revoke_store_invitation_usecase import (
    RevokeStoreInvitationUsecase,
)
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.store_invitation import StoreInvitation
from app.core.domain.models.store.enums.store_status import StoreStatus
from app.core.domain.models.store.store import Store
from app.core.domain.models.member.store_invitation import InviteCode
from app.core.ports.repositories.store_scope import UNSET

STORE_ID = UUID("22222222-2222-7222-8222-222222222222")
MEMBER_ID = "33333333-3333-7333-8333-333333333333"
SECRET = "test-invite-secret"
NOW = datetime(2026, 7, 9, tzinfo=timezone.utc)


def clock() -> datetime:
    return NOW


def _store(status: StoreStatus = StoreStatus.ONBOARDING) -> Store:
    store = Store.register(
        name="카페 서늘",
        store_type="CAFE",
        address="서울시 강남구",
        now=NOW,
    )
    store.status = status
    return store


def _open_invitation(*, expires_at: datetime, role: StoreRole = StoreRole.OWNER) -> StoreInvitation:
    return StoreInvitation(
        id=uuid4(),
        store_id=STORE_ID,
        code_hash="9b307fa6b2060fb1ae4d7acc91996ba702242505f8b67fefb1c3b93c8df22488",
        invite_role=role,
        expires_at=expires_at,
        created_at=NOW - timedelta(days=1),
    )


class FakeUnitOfWork:
    """`UnitOfWork` 대역 — 블록이 실제로 열렸다 닫혔는지, 예외로 나갔는지를 기록한다.

    포트가 커밋을 노출하지 않으므로(정상 종료 = 커밋) 여기서도 안 만든다. 대신 **블록 안에서
    무엇이 일어났는지**를 잴 수 있게 진입/종료 시점의 호출 로그 길이를 남긴다.
    """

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


class FakeStoreRepository:
    def __init__(self, store: Store | None):
        self._store = store
        self.find_calls: list[UUID] = []

    def find(self, store_id):
        self.find_calls.append(store_id)
        return self._store


class FakeStoreQueries:
    def __init__(self, *, store_exists: bool = True):
        self._exists = store_exists
        self.exists_calls: list[UUID] = []

    def exists(self, store_id) -> bool:
        self.exists_calls.append(store_id)
        return self._exists


class FakeStoreInvitationRepository:
    """정본 4슬롯 대역. `update` 는 **엔티티에 콜백을 실제로 먹인다.**"""

    def __init__(self, uow: FakeUnitOfWork, open_ones: list[StoreInvitation] | None = None):
        self._uow = uow
        self._open_ones = open_ones or []
        self.created: list[StoreInvitation] = []
        self.find_all_calls: list[dict] = []
        self.updated: list[StoreInvitation] = []
        # 슬롯이 UoW 블록 안에서 불렸는지 — 조율이 트랜잭션 밖으로 새면 여기가 False 가 된다.
        self.calls_inside_uow: list[str] = []
        self.create_error: Exception | None = None
        # 읽기(`find_all`)와 이 슬롯의 `FOR UPDATE` 사이에 그 키로 합류가 커밋된 상태를
        # 흉내 낸다 — 잠긴 행을 복원하면 **이미 쓰인 행**이다. 실 DB 그물은
        # `tests/integration/test_dashboard_invitation_api_db.py` 의 i16·i17.
        self.consumed_between_the_read_and_the_lock = False

    def find_all(self, *, store_id, invite_role=UNSET, used_at=UNSET, revoked_at=UNSET):
        self.calls_inside_uow.append(f"find_all(open={used_at is None and revoked_at is None})")
        self.find_all_calls.append(
            {
                "store_id": store_id,
                "invite_role": invite_role,
                "used_at": used_at,
                "revoked_at": revoked_at,
                "inside_uow": self._uow.open,
            }
        )
        return list(self._open_ones)

    def update(self, invitation_id, mutate):
        self.calls_inside_uow.append("update")
        target = next(one for one in self._open_ones if one.id == invitation_id)
        if self.consumed_between_the_read_and_the_lock:
            # 잠근 행은 저장값 그대로 복원된다 — 그 사이 소비됐으면 `used_at` 이 채워진
            # 채로 온다. 이 한 줄이 있어야 콜백이 그 상태를 실제로 보게 된다.
            target.used_at = NOW - timedelta(seconds=1)
        # 대역이 콜백을 **실제로** 먹인다 — 엔티티의 전이 가드가 여기서 돌아야 한다.
        mutate(target)
        self.updated.append(target)
        return target

    def create(self, invitation):
        self.calls_inside_uow.append("create")
        if self.create_error is not None:
            raise self.create_error
        self.created.append(invitation)
        return invitation


def _usecase(repo, store_repo, uow):
    # 재발급 규칙은 도메인 서비스가 진다 — 이 테스트는 그 서비스를 **진짜로** 태운다.
    # 대역으로 갈면 "선 초대를 폐기하고 새로 낸다"가 안 밟히고, 그게 이 파일이 재려는 것이다.
    return CreateStoreInvitationUsecase(
        StoreInvitationIssueService(repo),
        store_repo,
        uow,
        invite_code_hash_secret=SECRET,
        clock=clock,
    )


# "인자를 안 줬다" 와 "매장이 없다(None)" 를 구별하는 센티널 — `None` 을 기본값으로 쓰면
# 매장 부재 케이스를 아예 못 쓴다(3어휘 규약이 포트에서 막는 것과 같은 혼동이다).
_DEFAULT_STORE = object()


def _issue_usecase(*, store=_DEFAULT_STORE, open_ones=None):
    uow = FakeUnitOfWork()
    repo = FakeStoreInvitationRepository(uow, open_ones)
    store_repo = FakeStoreRepository(_store() if store is _DEFAULT_STORE else store)
    return _usecase(repo, store_repo, uow), repo, store_repo, uow


# ── 발급 ─────────────────────────────────────────────────────────────────────


def test_execute_generates_typeable_key_and_stores_its_hash():
    usecase, repo, _store_repo, uow = _issue_usecase()

    result = usecase.execute(store_id=STORE_ID, created_by_member_id=MEMBER_ID)

    # 반환 키: 8자, 헷갈리는 문자 없는 대문자/숫자만
    assert len(result.connection_key) == 8
    assert all(ch in InviteCode.ALPHABET for ch in result.connection_key)
    assert result.invite_role == "owner"
    assert result.store_id == STORE_ID
    assert result.expires_at.tzinfo is not None
    assert result.expires_at == NOW + timedelta(days=7)

    # 저장소에는 **엔티티**가 간다. 평문 키는 어디에도 안 실리고 해시만 남는다.
    invitation = repo.created[0]
    assert invitation.store_id == STORE_ID
    assert invitation.created_by_member_id == UUID(MEMBER_ID)
    assert invitation.invite_role == "owner"
    assert invitation.expires_at == result.expires_at
    # 발급 쪽과 소비 쪽이 같은 함수를 쓰는지 — 여기가 갈리면 무증상으로 합류가 막힌다.
    assert invitation.code_hash == InviteCode(value=result.connection_key).hashed(secret=SECRET)
    assert result.connection_key not in invitation.code_hash
    # 엔티티는 앱 시계로 `created_at` 을 채워 온다. **어댑터가 그 값을 안 쓴다**는 것이 계약이고
    # (30초 쿨다운이 DB 시계와 비교한다), 그 사실은 `_CANON_CRUD_ADAPTERS` 여섯째 칸이 잰다.
    assert invitation.created_at == NOW
    # 조율이 한 트랜잭션 안이다 — 블록 밖에서 저장소를 부르면 선행 폐기와 발급이 갈린다.
    assert uow.entered == 1
    assert uow.exited_with_exception is None


def test_execute_allows_null_created_by_member():
    usecase, repo, _store_repo, _uow = _issue_usecase()

    usecase.execute(store_id=STORE_ID, created_by_member_id=None)

    assert repo.created[0].created_by_member_id is None


def test_execute_generates_unique_keys_per_call():
    usecase, repo, _store_repo, _uow = _issue_usecase()

    keys = {
        usecase.execute(store_id=STORE_ID, created_by_member_id=MEMBER_ID).connection_key for _ in range(20)
    }

    assert len(keys) == 20
    # 키가 다르면 해시도 달라야 한다 — 같은 시크릿으로 같은 값이 나오면 대조가 무의미해진다.
    assert len({invitation.code_hash for invitation in repo.created}) == 20


def test_execute_revokes_the_open_invitation_before_creating_the_new_one():
    """재발급은 **자리를 먼저 비운다** — 부분 UNIQUE 가 (매장, 역할)당 열린 초대를 하나로 막는다."""
    open_one = _open_invitation(expires_at=NOW + timedelta(days=1))
    usecase, repo, _store_repo, _uow = _issue_usecase(open_ones=[open_one])

    usecase.execute(store_id=STORE_ID, created_by_member_id=MEMBER_ID)

    # 순서가 계약이다 — create 가 먼저면 INSERT 가 부분 UNIQUE 에 걸린다.
    assert repo.calls_inside_uow == ["find_all(open=True)", "update", "create"]
    # 폐기 시각은 **엔티티가** 정한 앱 시계 값이다(구 SQL 은 `func.now()` 였다).
    assert open_one.revoked_at == NOW
    # 열림 필터가 부분 UNIQUE 의 WHERE 절과 같은 술어여야 한다.
    assert repo.find_all_calls[0]["used_at"] is None
    assert repo.find_all_calls[0]["revoked_at"] is None
    assert repo.find_all_calls[0]["invite_role"] == StoreRole.OWNER
    assert repo.find_all_calls[0]["inside_uow"] is True


def test_execute_also_revokes_an_expired_open_invitation():
    """만료된 열린 행도 걷는다 — 그 행이 부분 UNIQUE 슬롯을 계속 차지하기 때문이다.

    폐기 경로(`RevokeStoreInvitationUsecase`)는 반대로 만료된 것을 안 센다. 그 비대칭이
    전 판본에서는 SQL 두 문장에 흩어져 있었고, 지금은 호출부의 `is_expired` 한 줄이다.
    """
    expired_open = _open_invitation(expires_at=NOW - timedelta(seconds=1))
    usecase, repo, _store_repo, _uow = _issue_usecase(open_ones=[expired_open])

    usecase.execute(store_id=STORE_ID, created_by_member_id=MEMBER_ID)

    assert expired_open.revoked_at == NOW
    assert repo.created


@pytest.mark.parametrize("status", [StoreStatus.INACTIVE, StoreStatus.ARCHIVED])
def test_execute_rejects_a_store_that_cannot_be_connected(status):
    """소비 게이트에서 영원히 거부될 죽은 키를 발급하지 않는다.

    코드는 **이 경로만의 것**이다(`STORE_NOT_CONNECTABLE`) — 같은 조건
    (`StoreStatus.is_connectable`)이 소비 쪽에서는 `STORE_NOT_ACTIVE`, 대시보드
    소속 부여에서는 `MEMBERSHIP_CONFLICT` 로 나간다. 2026-08-06 에
    `member_service.ensure_store_invitable` 이 인라인되면서 그 함수의 단위 테스트가 재던
    것이 여기(와 아래 둘)로 왔다.
    """
    usecase, repo, _store_repo, uow = _issue_usecase(store=_store(status))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(store_id=STORE_ID, created_by_member_id=MEMBER_ID)

    assert exc_info.value.error_code == MembershipErrorCode.STORE_NOT_CONNECTABLE
    assert repo.created == []
    # 게이트가 **제일 앞**이다 — 통과 못 하면 폐기 UPDATE 조차 발행되지 않는다.
    assert repo.calls_inside_uow == []
    assert uow.exited_with_exception is AppException


@pytest.mark.parametrize("status", [StoreStatus.ACTIVE, StoreStatus.ONBOARDING])
def test_execute_issues_for_a_connectable_store(status):
    """게이트의 **통과 쪽** — 운영 중이든 준비 중이든 키가 나온다.

    이 값이 없으면 조건을 뒤집거나 `False` 로 못 박아도 위 거부 테스트는 그대로 초록이다.
    ONBOARDING 이 특히 중요하다 — 첫 점주는 그 상태의 매장에 합류한다.
    """
    usecase, repo, _store_repo, _uow = _issue_usecase(store=_store(status))

    result = usecase.execute(store_id=STORE_ID, created_by_member_id=MEMBER_ID)

    assert result.store_id == STORE_ID
    assert len(repo.created) == 1


def test_execute_rejects_a_missing_store_with_404():
    """존재 판정이 상태 판정보다 **앞**이다 — 순서가 곧 404/409 계약이다."""
    usecase, repo, _store_repo, _uow = _issue_usecase(store=None)

    with pytest.raises(AppException) as exc_info:
        usecase.execute(store_id=STORE_ID, created_by_member_id=MEMBER_ID)

    assert exc_info.value.error_code == StoreErrorCode.STORE_NOT_FOUND
    assert repo.created == []


def test_execute_lets_the_rate_limit_out_of_the_unit_of_work():
    """쿨다운 429 는 `create` 안(어댑터·DB 시계)에서 나온다 — 그때 선행 폐기는 롤백된다."""
    open_one = _open_invitation(expires_at=NOW + timedelta(days=1))
    usecase, repo, _store_repo, uow = _issue_usecase(open_ones=[open_one])
    repo.create_error = AppException(MembershipErrorCode.INVITE_RATE_LIMITED)

    with pytest.raises(AppException) as exc_info:
        usecase.execute(store_id=STORE_ID, created_by_member_id=MEMBER_ID)

    assert exc_info.value.error_code == MembershipErrorCode.INVITE_RATE_LIMITED
    # 예외가 블록을 빠져나간다 = 구현체가 롤백한다. 폐기가 커밋된 채 남지 않는다.
    assert uow.exited_with_exception is AppException


# ── 폐기 ─────────────────────────────────────────────────────────────────────


def _revoke_usecase(*, open_ones=None, store_exists: bool = True):
    uow = FakeUnitOfWork()
    repo = FakeStoreInvitationRepository(uow, open_ones)
    queries = FakeStoreQueries(store_exists=store_exists)
    usecase = RevokeStoreInvitationUsecase(repo, queries, clock=clock)
    return usecase, repo, queries, uow


def test_revoke_execute_revokes_owner_key():
    open_one = _open_invitation(expires_at=NOW + timedelta(days=1))
    usecase, repo, queries, uow = _revoke_usecase(open_ones=[open_one])

    result = usecase.execute(store_id=STORE_ID)

    assert result.store_id == STORE_ID
    assert result.invite_role == "owner"
    assert result.revoked_count == 1
    # 폐기 시각은 엔티티가 정한 앱 시계 값이다.
    assert open_one.revoked_at == NOW
    assert queries.exists_calls == [STORE_ID]
    assert repo.find_all_calls[0]["invite_role"] == StoreRole.OWNER
    # 경계를 안 연다 — 부분 UNIQUE 가 열린 초대를 1로 고정해 쓰기가 하나뿐이다(2026-08-06).
    assert uow.entered == 0


def test_revoke_execute_does_not_count_an_expired_open_invitation():
    """폐기는 만료된 것을 세지 않는다 — 그 판정은 `StoreInvitation.is_expired` 것이다."""
    expired_open = _open_invitation(expires_at=NOW - timedelta(seconds=1))
    usecase, repo, _queries, _uow = _revoke_usecase(open_ones=[expired_open])

    result = usecase.execute(store_id=STORE_ID)

    assert result.revoked_count == 0
    assert expired_open.revoked_at is None
    assert repo.updated == []


def test_revoke_execute_does_not_stamp_an_invitation_consumed_before_the_lock():
    """읽기와 락 사이에 소비되면 폐기를 **안 찍고 세지도 않는다.**

    구 원자 `revoke` 는 한 문장 조건부 UPDATE 였고 `WHERE` 에 `used_at IS NULL` 이 있어
    이 경쟁이 0행으로 끝났다. 정본 U 로 접히면서 그 질문이 엔티티(`StoreInvitation.revoke`
    의 `is_open` 가드)로 올라왔다. 가드를 `revoked_at is None` 으로 되돌리면 여기가
    빨개진다 — used+revoked 라는 없는 상태가 남고, 그때부터 그 키의 소비 실패 코드가
    `INVITE_ALREADY_USED` 대신 `INVITE_REVOKED` 가 된다.

    `revoked_count` 도 함께 잰다: 후보 수를 세면 살아 있는 키를 껐다고 거짓 보고한다.
    """
    open_one = _open_invitation(expires_at=NOW + timedelta(days=1))
    usecase, repo, _queries, _uow = _revoke_usecase(open_ones=[open_one])
    repo.consumed_between_the_read_and_the_lock = True

    result = usecase.execute(store_id=STORE_ID)

    assert open_one.used_at is not None, "대역이 경쟁을 안 만들었다 — 이 그물이 비었다"
    assert open_one.revoked_at is None, "이미 쓰인 초대에 폐기가 찍혔다"
    assert result.revoked_count == 0, "안 끈 것을 껐다고 셌다"


def test_execute_does_not_stamp_an_open_invitation_consumed_before_the_lock():
    """재발급 경로에도 같은 창이 있다 — 소비된 행은 이미 부분 UNIQUE 슬롯을 비웠다.

    그래서 폐기를 건너뛰고도 새 키 발급은 그대로 진행된다.
    """
    open_one = _open_invitation(expires_at=NOW + timedelta(days=1))
    usecase, repo, _store_repo, _uow = _issue_usecase(open_ones=[open_one])
    repo.consumed_between_the_read_and_the_lock = True

    usecase.execute(store_id=STORE_ID, created_by_member_id=MEMBER_ID)

    assert open_one.used_at is not None, "대역이 경쟁을 안 만들었다 — 이 그물이 비었다"
    assert open_one.revoked_at is None, "이미 쓰인 초대에 폐기가 찍혔다"
    assert repo.created, "슬롯이 비어 있는데 새 키를 안 만들었다"


def test_revoke_execute_counts_zero_when_nothing_is_open():
    usecase, _repo, _queries, _uow = _revoke_usecase(open_ones=[])

    assert usecase.execute(store_id=STORE_ID).revoked_count == 0


def test_revoke_execute_raises_404_for_an_unknown_store():
    """구 원자가 매장 행을 잠그고 내던 404 — 빼면 없는 매장에 대한 DELETE 가 200 이 된다."""
    usecase, repo, _queries, uow = _revoke_usecase(store_exists=False)

    with pytest.raises(AppException) as exc_info:
        usecase.execute(store_id=STORE_ID)

    assert exc_info.value.error_code == StoreErrorCode.STORE_NOT_FOUND
    assert repo.calls_inside_uow == []
    # 존재 판정이 경계 밖이라 트랜잭션이 열리지도 않는다 — 롤백할 쓰기가 애초에 없다.
    assert uow.entered == 0
