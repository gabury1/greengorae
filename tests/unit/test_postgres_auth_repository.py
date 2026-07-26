"""PostgresAuthRepository — ORM 전환 후 SQL/Session 단언 유닛테스트 (O5).

전환 전 이 파일은 raw `engine.begin()`/`FakeEngine`+`FakeConnection` 기반으로
전 메서드를 SQL 문자열 단언으로 커버했다. ORM 전환(§5-1 확장, §8 O5)으로
`use_invitation_to_create_membership`의 멤버십 생성·초대 소진 표시,
`create_store_invitation`/`revoke_active_store_invitation`의 초대 revoke·
발급, `create_refresh_token`/`find_refresh_token`/`rotate_refresh_token`/
`revoke_refresh_token`이 `session.add()`/`select()`/`update()` Core 구문으로
바뀌면서, O1/O3(`test_postgres_work_order_repository.py`,
`test_postgres_dashboard_user_repository.py`)와 같은 FakeSession 스타일로
"Session에 뭐가 add/commit되는지" · "SQL/락이 원하는 모양으로 나가는지"를
다시 검증한다(체크리스트 "SQL단언 유닛테스트 재작성").

claim-or-upsert CTE(`find_or_create_member_by_oauth`), 조인 합성 read
(`find_active_membership_context_by_member_id*`), dev seed
(`ensure_dev_membership_context`), 초대 lock+검증 read는 §6 raw
by necessity/policy로 그대로 raw `text()`라 SQL 문자열 단언이 여전히
유효하다 — 그 부분만 옛 스타일을 유지한다.

행위 왕복(실제 발급→소비, refresh 회전 등)은 실 Postgres가 필요해 여기서
다루지 않는다 — 통합 테스트(`test_dashboard_invitation_api_db.py`,
`test_dashboard_user_api_db.py`, `test_mobile_store_isolation_db.py`,
`test_store_create_api_db.py`) 몫이다. 여기는 순수 Session 상호작용만
Fake로 검증한다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError

from app.common.error import AppException, AuthErrorCode, DashboardErrorCode
from app.core.adapters.outbound.persistence.orm.auth import (
    RefreshTokenRow,
)
from app.core.adapters.outbound.persistence.orm.invitation import (
    StoreInvitationRow,
)
from app.core.adapters.outbound.persistence.orm.member import MembershipRow
from app.core.adapters.outbound.persistence import dev_seed
from app.core.adapters.outbound.persistence.postgres_auth_repository import PostgresAuthRepository
from app.core.adapters.outbound.persistence.postgres_member_repository import PostgresMemberRepository
from app.core.ports.repositories.auth_repository import AuthMember, AuthMembershipContext, AuthRefreshToken


def _pg_sql(statement) -> str:
    """Core statement을 postgresql 방언으로 컴파일한 SQL 문자열(소문자).

    ORM 전환 후 raw `text()`가 사라져 execute에 params 딕셔너리가 따로 넘어오지
    않는다. 대신 표현식(select/pg_insert/update/delete)이 담은 구조와 바인드 값을
    실제 발행 방언(postgresql)으로 컴파일해 검증한다 — `ON CONFLICT`·CTE 같은
    pg 전용 구문은 기본 방언 `str()`엔 안 나오므로 방언 지정이 필요하다.
    """
    return str(statement.compile(dialect=postgresql.dialect())).lower()


def _pg_params(statement) -> dict[str, Any]:
    """Core statement의 바인드 파라미터 딕셔너리(postgresql 컴파일 기준).

    구 raw SQL 시절 `session.execute(sql, params)`의 `params`를 단언하던 것을,
    표현식에 실린 bindparam 값 검증으로 등가 대체한다.
    """
    return dict(statement.compile(dialect=postgresql.dialect()).params)


MEMBER_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a67")
STORE_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a68")
MEMBERSHIP_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a69")
INVITATION_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a70")
OLD_REFRESH_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a71")
NEW_REFRESH_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a72")


class FakeResult:
    """`session.execute(...)`의 반환값 — 호출부가 쓰는 접근자만 최소 구현."""

    def __init__(self, value: Any = None, rowcount: int | None = None):
        self._value = value
        self.rowcount = rowcount

    def scalar_one_or_none(self):
        return self._value

    def mappings(self) -> "FakeResult":
        return self

    def first(self):
        return self._value

    def all(self):
        return self._value


class FakeSession:
    def __init__(
        self,
        results: list[FakeResult],
        flush_exceptions: list[Exception | None] | None = None,
    ):
        self._results = list(results)
        self.calls: list[tuple[str, dict[str, Any] | None]] = []
        # execute된 실제 statement 객체도 보관 — Core 표현식(select/pg_insert/…)의
        # 구조·바인드 값을 postgresql 방언으로 컴파일해 검증하기 위함.
        self.statements: list[Any] = []
        self.added: list[Any] = []
        self.committed = False
        self.flush_count = 0
        self._flush_exceptions = list(flush_exceptions or [])

    def execute(self, statement, params: dict[str, Any] | None = None) -> FakeResult:
        self.calls.append((str(statement), params))
        self.statements.append(statement)
        return self._results.pop(0)

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    def flush(self) -> None:
        self.flush_count += 1
        if self._flush_exceptions:
            exc = self._flush_exceptions.pop(0)
            if exc is not None:
                raise exc

    def commit(self) -> None:
        self.committed = True

    def __enter__(self) -> "FakeSession":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False  # 예외는 삼키지 않는다 — Session.close()의 암묵적 rollback과 등가


class FakeSessionFactory:
    """`sessionmaker()` 대역 — 항상 같은 FakeSession 인스턴스를 반환."""

    def __init__(self, session: FakeSession):
        self._session = session

    def __call__(self) -> FakeSession:
        return self._session


class FakeDiag:
    def __init__(self, constraint_name: str):
        self.constraint_name = constraint_name


class FakeOrigWithDiag(Exception):
    def __init__(self, constraint_name: str):
        super().__init__("database constraint failure")
        self.diag = FakeDiag(constraint_name)


def membership_context_row(
    *,
    store_status: str = "ACTIVE",
    store_role: str = "owner",
):
    """_membership_context_select() 는 (MemberRow, StoreRow, MembershipRow) 세 엔티티를 통째로
    select 하므로, FakeResult.first() 도 그 3-튜플을 흉내낸다(컬럼 label dict 아님).
    _context() 가 orm 객체 속성(member.id 등)으로 읽으므로 SimpleNamespace 로 대역."""
    member = SimpleNamespace(
        id=MEMBER_ID,
        email="member@example.com",
        name="Tempio Member",
        oauth_provider="kakao",
        status="active",
        withdrawn_at=None,
    )
    store = SimpleNamespace(
        id=STORE_ID,
        name="Tempio Store",
        address="Seoul",
        status=store_status,
    )
    membership = SimpleNamespace(
        id=MEMBERSHIP_ID,
        member_id=MEMBER_ID,
        store_id=STORE_ID,
        store_role=store_role,
        status="active",
    )
    return (member, store, membership)


def invitation_state_row(
    *,
    expires_at: datetime,
    revoked_at: datetime | None = None,
    used_at: datetime | None = None,
    store_status: str = "ACTIVE",
    member_status: str = "active",
    member_withdrawn_at: datetime | None = None,
):
    """_raise_invitation_error 의 진단 SELECT 는 (StoreInvitationRow, StoreRow, MemberRow)
    세 엔티티를 통째로 select 한다 — .first() 가 그 3-튜플을 흉내내고, 코드가 orm
    속성(inv.revoked_at, store.status, member.status 등)으로 읽으므로 SimpleNamespace
    로 대역한다(컬럼 label dict 아님)."""
    invitation = SimpleNamespace(
        expires_at=expires_at,
        revoked_at=revoked_at,
        used_at=used_at,
    )
    store = SimpleNamespace(status=store_status)
    member = SimpleNamespace(status=member_status, withdrawn_at=member_withdrawn_at)
    return (invitation, store, member)


def _repo(session: FakeSession, *, invite_secret: str = "secret") -> PostgresMemberRepository:
    return PostgresMemberRepository(FakeSessionFactory(session), invite_code_hash_secret=invite_secret)


def _auth_repo(session: FakeSession) -> PostgresAuthRepository:
    return PostgresAuthRepository(FakeSessionFactory(session))


def test_constructor_rejects_empty_invite_hash_secret():
    session = FakeSession([])
    with pytest.raises(AppException) as exc_info:
        PostgresMemberRepository(FakeSessionFactory(session), invite_code_hash_secret="")
    assert exc_info.value.error_code == AuthErrorCode.AUTH_CONFIG_NOT_READY


class TestFindOrCreateMemberByOauth:
    def test_with_email_takes_advisory_lock_then_upserts_by_oauth_identity(self):
        session = FakeSession(
            [
                FakeResult(),  # (0) advisory lock
                FakeResult(
                    value={
                        "id": MEMBER_ID,
                        "email": "member@example.com",
                        "name": "Tempio Member",
                        "oauth_provider": "kakao",
                        "status": "active",
                        "withdrawn_at": None,
                    }
                ),  # (1) claim-or-upsert CTE
            ]
        )
        repo = _repo(session)

        member = repo.find_or_create_member_by_oauth(
            oauth_provider="kakao",
            oauth_subject="oauth-subject-1",
            email_normalized="member@example.com",
            name="Tempio Member",
            resolved_name="Tempio Member",
            can_claim=False,
        )

        assert member == AuthMember(
            id=MEMBER_ID,
            email="member@example.com",
            name="Tempio Member",
            oauth_provider="kakao",
            status="active",
            withdrawn_at=None,
        )
        # can_claim=False → claim UPDATE는 건너뛴다. 흐름 = advisory lock(call0) → upsert(call1).
        # 내부 SQL 형태가 아니라 '호출 몇 번·어떤 경로·무엇을 반환' 계약을 검증한다(리팩터 내성).
        assert len(session.calls) == 2
        advisory_sql, _ = session.calls[0]
        assert "pg_advisory_xact_lock" in advisory_sql
        upsert_sql = _pg_sql(session.statements[1])
        assert "insert into members" in upsert_sql
        assert "on conflict (oauth_provider, oauth_subject)" in upsert_sql
        assert session.committed is True

    def test_without_email_does_not_take_advisory_lock(self):
        session = FakeSession(
            [
                FakeResult(
                    value={
                        "id": MEMBER_ID,
                        "email": None,
                        "name": "사용자",
                        "oauth_provider": "apple",
                        "status": "active",
                        "withdrawn_at": None,
                    }
                ),
            ]
        )
        repo = _repo(session)

        member = repo.find_or_create_member_by_oauth(
            oauth_provider="apple",
            oauth_subject="apple-subject-no-email",
            email_normalized=None,
            name=None,
            resolved_name="사용자",
            can_claim=False,
        )

        assert member.id == MEMBER_ID
        # 이메일 없으면 advisory lock을 건너뛰고 upsert 한 문장만 execute한다.
        assert len(session.calls) == 1
        upsert_sql = _pg_sql(session.statements[0])
        assert "pg_advisory_xact_lock" not in upsert_sql
        assert "insert into members" in upsert_sql
        assert "on conflict (oauth_provider, oauth_subject)" in upsert_sql

    def test_verified_email_can_claim_pending_member(self):
        session = FakeSession(
            [
                FakeResult(),  # advisory lock
                FakeResult(
                    value={
                        "id": MEMBER_ID,
                        "email": "member@example.com",
                        "name": "Pending Member",
                        "oauth_provider": "google",
                        "status": "active",
                        "withdrawn_at": None,
                    }
                ),
            ]
        )
        repo = _repo(session)

        member = repo.find_or_create_member_by_oauth(
            oauth_provider="google",
            oauth_subject="google-subject-1",
            email_normalized="member@example.com",
            name="Google Member",
            resolved_name="Google Member",
            can_claim=True,
        )

        assert member.id == MEMBER_ID
        # can_claim=True + 이메일 → advisory lock 후 claim UPDATE 경로. FakeResult가 값을
        # 돌려주면 거기서 조기 반환(upsert까지 안 감). 흐름 = lock(call0) → claim UPDATE(call1).
        assert len(session.calls) == 2
        advisory_sql, _ = session.calls[0]
        assert "pg_advisory_xact_lock" in advisory_sql
        claim_sql = _pg_sql(session.statements[1])
        assert "update members" in claim_sql  # claim 경로 = UPDATE(create의 INSERT 아님)
        assert "insert into members" not in claim_sql


class TestFindActiveMembershipContext:
    def test_by_member_id_maps_row_to_context(self):
        session = FakeSession([FakeResult(value=membership_context_row(store_status="ONBOARDING"))])
        repo = _auth_repo(session)

        context = repo.find_active_membership_context_by_member_id(MEMBER_ID)

        assert isinstance(context, AuthMembershipContext)
        assert context.member.id == MEMBER_ID
        assert context.store.status == "ONBOARDING"
        # memberships→members→stores 조인 read를 Core select로. 조인 대상과
        # active/member_id 필터가 표현식으로 실려 나가는지 검증(구 raw 별칭 문자열 대체).
        stmt = session.statements[0]
        sql = _pg_sql(stmt)
        assert "from memberships" in sql
        assert "join members" in sql
        assert "join stores" in sql
        params = _pg_params(stmt)
        assert MEMBER_ID in params.values()
        # active 상태 필터가 바인드로 실린다(memberships/members 양쪽).
        assert "active" in params.values()
        # 단일 member 조회이므로 store_id 제약은 없다.
        assert STORE_ID not in params.values()

    def test_by_member_and_store_id_filters_store(self):
        session = FakeSession([FakeResult(value=membership_context_row(store_status="ACTIVE"))])
        repo = _auth_repo(session)

        context = repo.find_active_membership_context_by_member_id_and_store_id(MEMBER_ID, STORE_ID)

        assert context is not None
        assert context.store.id == STORE_ID
        # _and_store_id 변형은 memberships.store_id 필터가 추가된다.
        stmt = session.statements[0]
        sql = _pg_sql(stmt)
        assert "memberships.store_id = " in sql
        params = _pg_params(stmt)
        assert MEMBER_ID in params.values()
        assert STORE_ID in params.values()

    def test_returns_none_when_no_active_membership(self):
        session = FakeSession([FakeResult(value=None)])
        repo = _auth_repo(session)

        assert repo.find_active_membership_context_by_member_id(MEMBER_ID) is None


def test_ensure_dev_membership_context_upserts_seed_rows_then_selects_context():
    results = [FakeResult() for _ in range(14)] + [FakeResult(value=membership_context_row())]
    session = FakeSession(results)
    # container와 동일하게 dev_seed_fn을 명시 주입 — 저장소는 dev_seed를 스스로 import하지 않는다.
    repo = PostgresAuthRepository(
        FakeSessionFactory(session), dev_seed_fn=dev_seed.ensure_dev_membership_context
    )

    context = repo.ensure_dev_membership_context()

    assert isinstance(context, AuthMembershipContext)
    assert context.member.id == MEMBER_ID
    # 모든 dev seed upsert가 표현식(pg_insert/delete/select)으로 나간다 —
    # postgresql 컴파일 SQL에서 각 대상 테이블과 원자적 ON CONFLICT를 확인.
    sql = "\n---\n".join(_pg_sql(st) for st in session.statements)
    assert "insert into members" in sql
    assert "insert into stores" in sql
    assert "insert into memberships" in sql
    assert "insert into aircons" in sql
    assert "insert into hubs" in sql
    assert "insert into nodes" in sql
    assert "insert into control_policies" in sql
    assert "delete from sensor_readings" in sql
    assert "insert into sensor_readings" in sql
    assert "insert into comfort_feedback" in sql
    assert "insert into control_decisions" in sql
    assert "insert into device_commands" in sql
    # 시드는 원자적 upsert(ON CONFLICT DO UPDATE)로 표현된다.
    assert "on conflict" in sql
    # comfort_feedback 3종 중 PAUSE_AUTOMATION 타입이 바인드로 실려 나간다
    # (구 raw params["feedback_type"] 단언의 표현식 대응).
    assert any("PAUSE_AUTOMATION" in _pg_params(st).values() for st in session.statements)
    # 마지막은 memberships 조인 컨텍스트 SELECT.
    assert "from memberships" in sql
    assert len(session.calls) == 15
    assert session.committed is True


def test_ensure_dev_membership_context_without_injected_fn_raises():
    # dev_seed_fn을 안 넘긴(container를 거치지 않은) 생성 경로 방어 — 저장소가 dev_seed를
    # 스스로 import하지 않으므로, 주입이 없으면 명시적으로 실패해야 조용히 아무 일도
    # 안 하는 경로가 생기지 않는다.
    repo = _auth_repo(FakeSession([]))

    with pytest.raises(RuntimeError):
        repo.ensure_dev_membership_context()


class TestUseInvitationToCreateMembership:
    def _invitation_row(self, *, invite_role: str = "manager"):
        """lock+validity SELECT 는 (StoreInvitationRow, MemberRow, StoreRow) 세 엔티티를 통째로
        select 한다 — .first() 가 그 3-튜플을 흉내내고, 코드가 orm 속성
        (invitation_orm.store_id, member_orm.email, store_orm.name 등)으로 읽으므로
        SimpleNamespace 로 대역한다(컬럼 label dict 아님)."""
        invitation = SimpleNamespace(
            id=INVITATION_ID,
            store_id=STORE_ID,
            invite_role=invite_role,
        )
        member = SimpleNamespace(
            id=MEMBER_ID,
            email="member@example.com",
            name="Member",
            oauth_provider="kakao",
            status="active",
            withdrawn_at=None,
        )
        store = SimpleNamespace(
            id=STORE_ID,
            name="Store",
            address="Address",
            status="ACTIVE",
        )
        return (invitation, member, store)

    def test_happy_path_adds_membership_entity_and_marks_invitation_used(self, monkeypatch):
        monkeypatch.setattr(
            "app.core.adapters.outbound.persistence.postgres_member_repository.uuid7",
            lambda: MEMBERSHIP_ID,
        )
        session = FakeSession(
            [
                FakeResult(value=self._invitation_row(invite_role="manager")),  # lock+validity SELECT
                FakeResult(),  # UPDATE store_invitations set used_at
            ]
        )
        repo = _repo(session, invite_secret="invite-secret")

        context = repo.use_invitation_to_create_membership(MEMBER_ID, "  AbC-123  ")

        assert context.store.id == STORE_ID
        assert context.membership.store_role == "manager"
        # entity CRUD(§5-1 확장): session.add()로 들어간다 — 순수 텍스트 INSERT 아님.
        assert len(session.added) == 1
        added = session.added[0]
        assert isinstance(added, MembershipRow)
        assert added.id == MEMBERSHIP_ID
        assert added.member_id == MEMBER_ID
        assert added.store_id == STORE_ID
        assert added.store_role == "manager"
        assert added.status == "active"
        # 초대 소진 표시는 StoreInvitationRow 엔티티 대상 Core update()로 나간다.
        update_sql, _ = session.calls[1]
        assert "store_invitations" in update_sql.lower()
        assert "used_at" in update_sql.lower()
        assert session.flush_count == 1
        assert session.committed is True

    def test_owner_invitation_creates_owner_membership(self, monkeypatch):
        monkeypatch.setattr(
            "app.core.adapters.outbound.persistence.postgres_member_repository.uuid7",
            lambda: MEMBERSHIP_ID,
        )
        session = FakeSession(
            [
                FakeResult(value=self._invitation_row(invite_role="owner")),
                FakeResult(),
            ]
        )
        repo = _repo(session, invite_secret="invite-secret")

        context = repo.use_invitation_to_create_membership(MEMBER_ID, "owner-code")

        assert context.membership.store_role == "owner"
        assert session.added[0].store_role == "owner"

    def test_maps_membership_unique_race_to_member_already_has_store(self, monkeypatch):
        monkeypatch.setattr(
            "app.core.adapters.outbound.persistence.postgres_member_repository.uuid7",
            lambda: MEMBERSHIP_ID,
        )
        session = FakeSession(
            [FakeResult(value=self._invitation_row())],
            flush_exceptions=[
                IntegrityError(
                    "insert memberships",
                    {},
                    Exception("uq_memberships_active_member_one_store"),
                )
            ],
        )
        repo = _repo(session)

        with pytest.raises(AppException) as exc_info:
            repo.use_invitation_to_create_membership(MEMBER_ID, "INVITE-CODE")

        assert exc_info.value.error_code == AuthErrorCode.AUTH_MEMBER_ALREADY_HAS_STORE
        assert isinstance(exc_info.value.__cause__, IntegrityError)
        # 소진 표시 UPDATE는 flush 실패 이후 도달하지 않는다.
        assert len(session.calls) == 1
        assert session.committed is False

    def test_reraises_unexpected_membership_insert_integrity_error(self, monkeypatch):
        monkeypatch.setattr(
            "app.core.adapters.outbound.persistence.postgres_member_repository.uuid7",
            lambda: MEMBERSHIP_ID,
        )
        integrity_error = IntegrityError(
            "insert memberships",
            {},
            FakeOrigWithDiag("fk_memberships_store_id_stores"),
        )
        session = FakeSession(
            [FakeResult(value=self._invitation_row())],
            flush_exceptions=[integrity_error],
        )
        repo = _repo(session)

        with pytest.raises(IntegrityError) as exc_info:
            repo.use_invitation_to_create_membership(MEMBER_ID, "INVITE-CODE")

        assert exc_info.value is integrity_error
        assert len(session.calls) == 1
        assert session.committed is False

    def test_rejects_member_with_existing_active_membership(self):
        session = FakeSession(
            [
                FakeResult(value=None),  # lock+validity SELECT — no match
                FakeResult(
                    value=invitation_state_row(
                        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
                    )
                ),
                # 활성 멤버십 존재 확인 SELECT — select(MembershipRow.id).first() 이
                # non-None Row 를 반환하는 상황을 흉내낸다(id 1-튜플).
                FakeResult(value=(MEMBERSHIP_ID,)),
            ]
        )
        repo = _repo(session, invite_secret="invite-secret")

        with pytest.raises(AppException) as exc_info:
            repo.use_invitation_to_create_membership(MEMBER_ID, "invite-code")

        assert exc_info.value.error_code == AuthErrorCode.AUTH_MEMBER_ALREADY_HAS_STORE
        assert session.added == []

    def test_rejects_invalid_invite_without_context(self):
        session = FakeSession([FakeResult(value=None), FakeResult(value=None)])
        repo = _repo(session, invite_secret="invite-secret")

        with pytest.raises(AppException) as exc_info:
            repo.use_invitation_to_create_membership(MEMBER_ID, "missing")

        assert exc_info.value.error_code == AuthErrorCode.AUTH_INVITE_INVALID

    def test_maps_invite_state_errors(self):
        expired_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        valid_expires_at = datetime.now(timezone.utc) + timedelta(days=1)
        cases = [
            (
                invitation_state_row(
                    expires_at=valid_expires_at,
                    revoked_at=datetime.now(timezone.utc),
                ),
                AuthErrorCode.AUTH_INVITE_REVOKED,
            ),
            (
                invitation_state_row(
                    expires_at=valid_expires_at,
                    used_at=datetime.now(timezone.utc),
                ),
                AuthErrorCode.AUTH_INVITE_ALREADY_USED,
            ),
            (
                invitation_state_row(expires_at=expired_at),
                AuthErrorCode.AUTH_INVITE_EXPIRED,
            ),
            (
                invitation_state_row(
                    expires_at=valid_expires_at,
                    store_status="INACTIVE",
                ),
                AuthErrorCode.AUTH_STORE_NOT_ACTIVE,
            ),
            (
                invitation_state_row(
                    expires_at=valid_expires_at,
                    member_status="suspended",
                ),
                AuthErrorCode.AUTH_MEMBER_NOT_ALLOWED,
            ),
        ]

        for state_row, expected_error in cases:
            session = FakeSession([FakeResult(value=None), FakeResult(value=state_row)])
            repo = _repo(session, invite_secret="invite-secret")

            with pytest.raises(AppException) as exc_info:
                repo.use_invitation_to_create_membership(MEMBER_ID, "known")

            assert exc_info.value.error_code == expected_error


class TestCreateStoreInvitation:
    def test_happy_path_revokes_prior_owner_invite_then_adds_entity(self, monkeypatch):
        invitation_id = uuid4()
        monkeypatch.setattr(
            "app.core.adapters.outbound.persistence.postgres_member_repository.uuid7",
            lambda: invitation_id,
        )
        expires_at = datetime.now(timezone.utc) + timedelta(days=7)
        session = FakeSession(
            [
                FakeResult(value={"status": "ONBOARDING"}),  # stores FOR UPDATE
                FakeResult(value=None),  # rate-limit 최근 발급 없음
                FakeResult(),  # revoke prior owner invitations (Core update)
            ]
        )
        repo = _repo(session)

        repo.create_store_invitation(
            store_id=STORE_ID,
            connection_key="connect-key",
            invite_role="owner",
            expires_at=expires_at,
            created_by_member_id=None,
        )

        revoke_sql, _ = session.calls[2]
        assert "store_invitations" in revoke_sql.lower()
        assert "revoked_at" in revoke_sql.lower()
        assert len(session.added) == 1
        added = session.added[0]
        assert isinstance(added, StoreInvitationRow)
        assert added.id == invitation_id
        assert added.store_id == STORE_ID
        assert added.invite_role == "owner"
        assert added.created_by_member_id is None
        assert session.committed is True

    def test_drops_attribution_when_member_not_found(self, monkeypatch):
        monkeypatch.setattr(
            "app.core.adapters.outbound.persistence.postgres_member_repository.uuid7",
            lambda: uuid4(),
        )
        creator_id = uuid4()
        expires_at = datetime.now(timezone.utc) + timedelta(days=7)
        session = FakeSession(
            [
                FakeResult(value={"status": "ACTIVE"}),
                FakeResult(value=None),
                FakeResult(value=None),  # member_exists — 없음
                FakeResult(),  # revoke
            ]
        )
        repo = _repo(session)

        repo.create_store_invitation(
            store_id=STORE_ID,
            connection_key="connect-key",
            invite_role="owner",
            expires_at=expires_at,
            created_by_member_id=creator_id,
        )

        assert session.added[0].created_by_member_id is None

    def test_store_not_found_raises(self):
        session = FakeSession([FakeResult(value=None)])
        repo = _repo(session)

        with pytest.raises(AppException) as exc_info:
            repo.create_store_invitation(
                store_id=STORE_ID,
                connection_key="k",
                invite_role="owner",
                expires_at=datetime.now(timezone.utc) + timedelta(days=1),
                created_by_member_id=None,
            )
        assert exc_info.value.error_code == DashboardErrorCode.STORE_NOT_FOUND
        assert session.added == []

    def test_store_not_connectable_raises(self):
        session = FakeSession([FakeResult(value={"status": "ARCHIVED"})])
        repo = _repo(session)

        with pytest.raises(AppException) as exc_info:
            repo.create_store_invitation(
                store_id=STORE_ID,
                connection_key="k",
                invite_role="owner",
                expires_at=datetime.now(timezone.utc) + timedelta(days=1),
                created_by_member_id=None,
            )
        assert exc_info.value.error_code == DashboardErrorCode.STORE_NOT_CONNECTABLE

    def test_rate_limited_raises(self):
        session = FakeSession(
            [
                FakeResult(value={"status": "ONBOARDING"}),
                FakeResult(value=(1,)),  # 최근 발급 있음
            ]
        )
        repo = _repo(session)

        with pytest.raises(AppException) as exc_info:
            repo.create_store_invitation(
                store_id=STORE_ID,
                connection_key="k",
                invite_role="owner",
                expires_at=datetime.now(timezone.utc) + timedelta(days=1),
                created_by_member_id=None,
            )
        assert exc_info.value.error_code == DashboardErrorCode.INVITATION_RATE_LIMITED
        assert session.added == []


class TestRevokeActiveStoreInvitation:
    def test_happy_path_returns_rowcount(self):
        session = FakeSession(
            [
                FakeResult(value=(1,)),  # stores FOR UPDATE existence
                FakeResult(rowcount=1),  # Core update revoke
            ]
        )
        repo = _repo(session)

        revoked = repo.revoke_active_store_invitation(STORE_ID, "owner")

        assert revoked == 1
        update_sql, _ = session.calls[1]
        assert "store_invitations" in update_sql.lower()
        assert session.committed is True

    def test_store_not_found_raises(self):
        session = FakeSession([FakeResult(value=None)])
        repo = _repo(session)

        with pytest.raises(AppException) as exc_info:
            repo.revoke_active_store_invitation(STORE_ID, "owner")
        assert exc_info.value.error_code == DashboardErrorCode.STORE_NOT_FOUND


class TestRefreshTokenLifecycle:
    def test_create_revokes_existing_then_adds_new_token(self):
        expires_at = datetime.now(timezone.utc) + timedelta(days=60)
        session = FakeSession(
            [
                FakeResult(),  # revoke existing active tokens for member
            ]
        )
        repo = _auth_repo(session)

        created = repo.create_refresh_token(OLD_REFRESH_ID, MEMBER_ID, expires_at)

        assert created == AuthRefreshToken(
            id=OLD_REFRESH_ID,
            member_id=MEMBER_ID,
            expires_at=expires_at,
            revoked_at=None,
        )
        revoke_sql, _ = session.calls[0]
        assert "refresh_tokens" in revoke_sql.lower()
        assert len(session.added) == 1
        added = session.added[0]
        assert isinstance(added, RefreshTokenRow)
        assert added.id == OLD_REFRESH_ID
        assert added.member_id == MEMBER_ID
        assert session.committed is True

    def test_find_returns_token_when_present(self):
        expires_at = datetime.now(timezone.utc) + timedelta(days=60)
        entity = RefreshTokenRow(
            id=OLD_REFRESH_ID,
            member_id=MEMBER_ID,
            expires_at=expires_at,
        )
        session = FakeSession([FakeResult(value=entity)])
        repo = _auth_repo(session)

        found = repo.find_refresh_token(OLD_REFRESH_ID)

        assert found == AuthRefreshToken(
            id=OLD_REFRESH_ID,
            member_id=MEMBER_ID,
            expires_at=expires_at,
            revoked_at=None,
        )

    def test_find_returns_none_when_absent(self):
        session = FakeSession([FakeResult(value=None)])
        repo = _auth_repo(session)

        assert repo.find_refresh_token(OLD_REFRESH_ID) is None

    def test_rotate_revokes_current_then_adds_next(self):
        expires_at = datetime.now(timezone.utc) + timedelta(days=60)
        session = FakeSession([FakeResult(rowcount=1)])
        repo = _auth_repo(session)

        rotated = repo.rotate_refresh_token(
            OLD_REFRESH_ID,
            NEW_REFRESH_ID,
            MEMBER_ID,
            expires_at,
        )

        assert rotated == AuthRefreshToken(
            id=NEW_REFRESH_ID,
            member_id=MEMBER_ID,
            expires_at=expires_at,
            revoked_at=None,
        )
        sql, _ = session.calls[0]
        assert "refresh_tokens" in sql.lower()
        assert len(session.added) == 1
        assert session.added[0].id == NEW_REFRESH_ID
        assert session.committed is True

    def test_rotate_fails_when_current_token_was_not_revoked(self):
        expires_at = datetime.now(timezone.utc) + timedelta(days=60)
        session = FakeSession([FakeResult(rowcount=0)])
        repo = _auth_repo(session)

        with pytest.raises(AppException) as exc_info:
            repo.rotate_refresh_token(
                OLD_REFRESH_ID,
                NEW_REFRESH_ID,
                MEMBER_ID,
                expires_at,
            )

        assert exc_info.value.error_code == AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED
        assert session.added == []
        assert session.committed is False

    def test_revoke_issues_coalesce_update(self):
        session = FakeSession([FakeResult()])
        repo = _auth_repo(session)

        repo.revoke_refresh_token(NEW_REFRESH_ID)

        sql, _ = session.calls[0]
        assert "refresh_tokens" in sql.lower()
        assert session.committed is True
