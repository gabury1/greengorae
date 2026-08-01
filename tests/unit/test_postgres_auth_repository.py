"""PostgresAuthRepository — ORM 전환 후 SQL/Session 단언 유닛테스트 (O5).

전환 전 이 파일은 raw `engine.begin()`/`FakeEngine`+`FakeConnection` 기반으로
전 메서드를 SQL 문자열 단언으로 커버했다. ORM 전환(§5-1 확장, §8 O5)으로
`redeem` 의 소속 생성·초대 소진 표시, `issue`/`revoke` 의 초대 발급·폐기
(2026-08-01 전에는 `use_invitation_to_create_membership`/`create_store_invitation`/
`revoke_active_store_invitation` 이었고 `MemberRepository` 에 있었다), 그리고
refresh token 정본 슬롯(C `create` · R `find`/`find_all` · U `update` — 2026-08-01 에는
원자 `issue`/`rotate` 였고 그 전에는 `create_refresh_token`/`find_refresh_token`/
`rotate_refresh_token`/`revoke_refresh_token` 이었다)이 `insert()`/`select()`/`update()` Core 구문으로
바뀌면서, O1/O3(`test_postgres_work_order_repository.py`,
`test_postgres_dashboard_user_repository.py`)와 같은 FakeSession 스타일로
"Session에 뭐가 add/commit되는지" · "SQL/락이 원하는 모양으로 나가는지"를
다시 검증한다(체크리스트 "SQL단언 유닛테스트 재작성").

claim-or-upsert(원자 `claim`, 구 `find_or_create_member_by_oauth`), 조인 합성 read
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

from app.common.error import AppException, AuthErrorCode, MemberErrorCode, StoreErrorCode
from app.core.adapters.outbound.persistence.orm.invitation import (
    StoreInvitationRow,
)
from app.core.adapters.outbound.persistence.orm.member import MembershipRow
from app.core.adapters.outbound.persistence.orm.auth import (
    RefreshTokenRow,
)
from app.core.adapters.outbound.persistence import dev_seed
from app.core.adapters.outbound.persistence.postgres_auth_queries import PostgresAuthQueries
from app.core.adapters.outbound.persistence.postgres_auth_repository import PostgresAuthRepository
from app.core.adapters.outbound.persistence.postgres_member_repository import PostgresMemberRepository
from app.core.adapters.outbound.persistence.postgres_store_invitation_repository import (
    PostgresStoreInvitationRepository,
)
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.member import Member
from app.core.domain.models.auth.refresh_token import RefreshToken
from app.core.ports.repositories.auth_repository import AuthMembershipContext
from app.core.domain.models.member.store_invitation import StoreInvitation
from app.core.ports.repositories.auth_repository import AuthMembershipContext, AuthRefreshToken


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
NOW = datetime(2026, 7, 28, tzinfo=timezone.utc)
STORE_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a68")
MEMBERSHIP_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a69")
INVITATION_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a70")
OLD_REFRESH_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a71")
NEW_REFRESH_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a72")


def _member_row(**overrides) -> dict[str, Any]:
    """`select(members).mappings()` 가 돌려주는 행 흉내 — 엔티티를 세우려면 전 필드가 필요하다.

    2026-08-01 전환에서 복원이 `Member.model_validate(row, from_attributes=True)` 에서
    `Member.model_validate(dict(row))` 로 바뀌었다(`select(MemberRow)` ORM 객체가 아니라
    `select(members)` Core 행을 `.mappings()` 로 받는다). 그래서 대역도 dict 다.
    """
    fields = dict(
        id=MEMBER_ID,
        email="member@example.com",
        name="Tempio Member",
        phone=None,
        birthdate=None,
        gender=None,
        region=None,
        oauth_provider="kakao",
        oauth_subject="oauth-subject-1",
        is_platform_admin=False,
        status="active",
        withdrawn_at=None,
        terms_agreed_at=None,
        privacy_agreed_at=None,
        marketing_opt_in=False,
        created_at=NOW,
        updated_at=NOW,
    )
    fields.update(overrides)
    return fields


class FakeResult:
    """`session.execute(...)`의 반환값 — 호출부가 쓰는 접근자만 최소 구현."""

    def __init__(self, value: Any = None, rowcount: int | None = None):
        self._value = value
        self.rowcount = rowcount
        # 어느 종결자로 읽었는지 — 단건 슬롯이 `.one_or_none()` 인지 `.first()` 인지를
        # 재기 위해서다. `.first()` 는 2행을 조용히 삼키므로 둘은 같은 값이 아니다.
        self.terminals: list[str] = []

    def scalar_one_or_none(self):
        self.terminals.append("scalar_one_or_none")
        return self._value

    def one_or_none(self):
        # 실물은 2행 이상이면 예외지만, 대역은 준 값을 그대로 돌려준다 — 이 파일이 재는 것은
        # "어느 접근자를 쓰는가"(`.first()` 가 아니라 `.one_or_none()`)이지 다중행 방어가 아니다.
        # ⚠️ 이 메서드가 한때 **두 번 정의**돼 있었다(2026-08-01 Member 합류). 뒤엣것이
        #    `terminals` 에 안 적어서 `mapping_terminals` 가 조용히 비었고, "단건 슬롯이
        #    `.one_or_none()` 인가"를 재는 어서션이 못 재게 됐다. 중복 정의는 파이썬이
        #    경고하지 않는다 — 합칠 때 대역 클래스를 눈으로 세라.
        self.terminals.append("one_or_none")
        return self._value

    def one(self):
        # 실물은 0행·2행이면 예외다. 대역은 준 값을 그대로 돌려주되 **어느 접근자를 썼는지**
        # 는 남긴다 — C 슬롯이 `.first()`(0행을 `None` 으로 삼킨다)로 바뀌면 그 순간
        # `RefreshToken(**None)` 이 무번역 500 이 되므로 그 갈아치우기를 잡아야 한다.
        self.terminals.append("one")
        return self._value

    def mappings(self) -> "FakeResult":
        return self

    def scalars(self) -> "FakeResult":
        return self

    def first(self):
        self.terminals.append("first")
        return self._value

    def all(self):
        self.terminals.append("all")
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
        self.issued: list[FakeResult] = []
        self.added: list[Any] = []
        self.committed = False
        self.flush_count = 0
        self._flush_exceptions = list(flush_exceptions or [])

    def execute(self, statement, params: dict[str, Any] | None = None) -> FakeResult:
        self.calls.append((str(statement), params))
        self.statements.append(statement)
        result = self._results.pop(0)
        self.issued.append(result)
        return result

    @property
    def mapping_terminals(self) -> list[str]:
        """발행된 결과들이 실제로 불린 종결자 목록(발행 순서)."""
        return [terminal for result in self.issued for terminal in result.terminals]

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


def _repo(session: FakeSession) -> PostgresMemberRepository:
    """회원 한 사람의 정본 어댑터. 2026-08-01 전환에서 초대 시크릿을 안 받게 됐다 —
    초대는 다른 엔티티라 다른 저장소(`PostgresStoreInvitationRepository`)로 갈렸다."""
    return PostgresMemberRepository(FakeSessionFactory(session))


def _invitation_repo(
    session: FakeSession, *, invite_secret: str = "secret"
) -> PostgresStoreInvitationRepository:
    return PostgresStoreInvitationRepository(
        FakeSessionFactory(session), invite_code_hash_secret=invite_secret
    )


def _issued(*, store_id=STORE_ID, role=StoreRole.OWNER, created_by=None) -> StoreInvitation:
    """유스케이스가 세워 넘기는 초대 엔티티 — 저장소는 판정이 끝난 이것만 받는다.

    `created_at` 은 여기서 앱 시계로 채워지지만 **어댑터가 그 값을 안 쓴다**(DB 시계 유지).
    그 사실의 래칫은 `tests/unit/test_orm_conventions.py` 의 `_ATOMIC_CREATE_SLOTS` 다.
    """
    return StoreInvitation.issue(
        store_id=store_id,
        code_hash="hash-of-connect-key",
        role=role,
        now=NOW,
        ttl=timedelta(days=7),
        created_by_member_id=created_by,
    )


def _auth_repo(session: FakeSession) -> PostgresAuthRepository:
    return PostgresAuthRepository(FakeSessionFactory(session))


def _auth_queries(session: FakeSession) -> PostgresAuthQueries:
    """조회 구현(`PostgresAuthQueries`) — 정본과 같은 session_factory 하나만 받는다."""
    return PostgresAuthQueries(FakeSessionFactory(session))


def test_constructor_rejects_empty_invite_hash_secret():
    """시크릿을 쥐는 쪽이 초대 저장소로 옮겨졌다 — 설정 게이트도 함께 옮겨왔다."""
    session = FakeSession([])
    with pytest.raises(AppException) as exc_info:
        PostgresStoreInvitationRepository(FakeSessionFactory(session), invite_code_hash_secret="")
    assert exc_info.value.error_code == AuthErrorCode.AUTH_CONFIG_NOT_READY


def _registering(name, *, email, provider="kakao", subject="oauth-subject-1") -> Member:
    """유즈케이스가 세워 넘기는 엔티티 — 저장소는 판정이 끝난 이것만 받는다."""
    return Member.register(
        oauth_provider=provider,
        oauth_subject=subject,
        name=name,
        email=email,
        now=NOW,
    )


class TestClaim:
    """소셜 신원으로 회원을 찾고 없으면 등록하는 경로.

    내부 SQL 문자열이 아니라 **호출 몇 번·어떤 순서·무엇을 반환**을 본다(리팩터 내성).
    흐름은 ① advisory lock(이메일 있을 때만) ② 신원으로 조회 ③ 없으면 INSERT 다.
    """

    def test_known_identity_is_returned_without_writing(self):
        """재로그인은 아무것도 쓰지 않는다.

        전에는 `ON CONFLICT DO UPDATE` 로 매 로그인마다 provider 값을 덮었다. 그 갱신을
        걷어낸 것이 이 테스트의 요점이라, INSERT 가 한 번도 나가지 않는지를 못박는다.
        """
        session = FakeSession([FakeResult(), FakeResult(value=_member_row())])
        repo = _repo(session)

        member = repo.claim(_registering("provider 가 준 새 이름", email="member@example.com"))

        assert member.name == "Tempio Member"  # 기존 값이 이긴다
        assert len(session.calls) == 2
        assert "pg_advisory_xact_lock" in session.calls[0][0]
        assert all("insert into members" not in _pg_sql(s) for s in session.statements)
        assert session.committed is True

    def test_unknown_identity_is_registered(self):
        session = FakeSession([FakeResult(), FakeResult(value=None), FakeResult(value=MEMBER_ID)])
        repo = _repo(session)

        member = repo.claim(_registering("Tempio Member", email="member@example.com"))

        # 넘긴 엔티티가 그대로 돌아온다(이메일은 값객체로 정규화된 상태).
        assert member.email.value == "member@example.com"
        assert member.name == "Tempio Member"
        insert_sql = _pg_sql(session.statements[2])
        assert "insert into members" in insert_sql
        # 경합에 진 쪽이 조용히 실패하고 ①로 되돌아갈 수 있어야 한다.
        assert "on conflict (oauth_provider, oauth_subject) do nothing" in insert_sql

    def test_without_email_does_not_take_advisory_lock(self):
        """이메일 없는 신원(애플 비공개 릴레이 등)은 직렬화 키가 없어 락을 건너뛴다."""
        session = FakeSession([FakeResult(value=None), FakeResult(value=MEMBER_ID)])
        repo = _repo(session)

        member = repo.claim(
            _registering(None, email=None, provider="apple", subject="apple-subject-no-email")
        )

        assert member.email is None
        assert member.name == "사용자"
        assert all("pg_advisory_xact_lock" not in _pg_sql(s) for s in session.statements)


class TestFindActiveMembershipContext:
    def test_by_member_id_maps_row_to_context(self):
        session = FakeSession([FakeResult(value=membership_context_row(store_status="ONBOARDING"))])
        repo = _auth_queries(session)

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
        repo = _auth_queries(session)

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
        repo = _auth_queries(session)

        assert repo.find_active_membership_context_by_member_id(MEMBER_ID) is None


def test_ensure_dev_membership_context_upserts_seed_rows_then_selects_context():
    results = [FakeResult() for _ in range(13)] + [FakeResult(value=membership_context_row())]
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
    assert "insert into device_commands" in sql
    # 시드는 원자적 upsert(ON CONFLICT DO UPDATE)로 표현된다.
    assert "on conflict" in sql
    # comfort_feedback 3종 중 PAUSE_AUTOMATION 타입이 바인드로 실려 나간다
    # (구 raw params["feedback_type"] 단언의 표현식 대응).
    assert any("PAUSE_AUTOMATION" in _pg_params(st).values() for st in session.statements)
    # 마지막은 memberships 조인 컨텍스트 SELECT.
    assert "from memberships" in sql
    # 15 → 14: control_decisions upsert 1건이 빠졌다(자동제어 철거로 시드 대상 아님).
    assert len(session.calls) == 14
    assert session.committed is True


def test_ensure_dev_membership_context_without_injected_fn_raises():
    # dev_seed_fn을 안 넘긴(container를 거치지 않은) 생성 경로 방어 — 저장소가 dev_seed를
    # 스스로 import하지 않으므로, 주입이 없으면 명시적으로 실패해야 조용히 아무 일도
    # 안 하는 경로가 생기지 않는다.
    repo = _auth_repo(FakeSession([]))

    with pytest.raises(RuntimeError):
        repo.ensure_dev_membership_context()


class TestRedeem:
    """연결 키 소비 — 초대 소진 표시 + 소속 생성, 두 테이블 한 트랜잭션.

    2026-08-01 전환으로 소속 INSERT 가 `session.add(MembershipRow(...))` 에서 공유 헬퍼
    `membership_helpers.insert_membership` 의 Core `insert()` 로 바뀌었다 — `memberships`
    로 가는 INSERT 를 한 문장으로 모으고 드리프트 래칫(`_ATOMIC_CREATE_SLOTS`)의 사정거리
    안에 두기 위해서다. 그래서 아래 단언이 `session.added` 가 아니라 **발행된 statement**
    를 본다.
    """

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

    @staticmethod
    def _fix_membership_id(monkeypatch):
        """소속 식별자는 이제 **엔티티 팩토리**(`Membership.grant`)가 만든다 — 저장소가 아니라.

        monkeypatch 대상이 어댑터에서 도메인 모듈로 옮겨간 것 자체가 "식별자를 정하는 자리가
        하나"라는 판정의 증거다.
        """
        monkeypatch.setattr(
            "app.core.domain.models.member.membership.uuid7",
            lambda: MEMBERSHIP_ID,
        )

    def test_happy_path_inserts_membership_entity_and_marks_invitation_used(self, monkeypatch):
        self._fix_membership_id(monkeypatch)
        session = FakeSession(
            [
                FakeResult(value=self._invitation_row(invite_role="manager")),  # lock+validity SELECT
                FakeResult(),  # insert memberships
                FakeResult(),  # UPDATE store_invitations set used_at
            ]
        )
        repo = _invitation_repo(session, invite_secret="invite-secret")

        context = repo.redeem(code="  AbC-123  ", member_id=MEMBER_ID, now=NOW)

        assert context.store.id == STORE_ID
        assert context.membership.store_role == "manager"
        insert_sql = _pg_sql(session.statements[1])
        assert "insert into memberships" in insert_sql
        params = _pg_params(session.statements[1])
        assert params["id"] == MEMBERSHIP_ID
        assert params["member_id"] == MEMBER_ID
        assert params["store_id"] == STORE_ID
        assert params["store_role"] == "manager"
        assert params["status"] == "active"
        # 시각 둘은 **일부러** 안 실린다 — `server_default now()`(DB 시계)를 받는다.
        assert "created_at" not in params and "updated_at" not in params
        # 초대 소진 표시는 StoreInvitationRow 엔티티 대상 Core update()로 나간다.
        update_sql, _ = session.calls[2]
        assert "store_invitations" in update_sql.lower()
        assert "used_at" in update_sql.lower()
        assert session.flush_count == 1
        assert session.committed is True

    def test_owner_invitation_creates_owner_membership(self, monkeypatch):
        self._fix_membership_id(monkeypatch)
        session = FakeSession(
            [
                FakeResult(value=self._invitation_row(invite_role="owner")),
                FakeResult(),
                FakeResult(),
            ]
        )
        repo = _invitation_repo(session, invite_secret="invite-secret")

        context = repo.redeem(code="owner-code", member_id=MEMBER_ID, now=NOW)

        assert context.membership.store_role == "owner"
        assert _pg_params(session.statements[1])["store_role"] == "owner"

    def test_maps_membership_unique_race_to_member_already_has_store(self, monkeypatch):
        self._fix_membership_id(monkeypatch)
        session = FakeSession(
            [
                FakeResult(value=self._invitation_row()),
                FakeResult(),  # insert memberships
            ],
            flush_exceptions=[
                IntegrityError(
                    "insert memberships",
                    {},
                    Exception("uq_memberships_member_id_store_id"),
                )
            ],
        )
        repo = _invitation_repo(session)

        with pytest.raises(AppException) as exc_info:
            repo.redeem(code="INVITE-CODE", member_id=MEMBER_ID, now=NOW)

        assert exc_info.value.error_code == AuthErrorCode.AUTH_MEMBER_ALREADY_HAS_STORE
        assert isinstance(exc_info.value.__cause__, IntegrityError)
        # 소진 표시 UPDATE는 flush 실패 이후 도달하지 않는다.
        assert len(session.calls) == 2
        assert session.committed is False

    def test_reraises_unexpected_membership_insert_integrity_error(self, monkeypatch):
        self._fix_membership_id(monkeypatch)
        integrity_error = IntegrityError(
            "insert memberships",
            {},
            FakeOrigWithDiag("fk_memberships_store_id_stores"),
        )
        session = FakeSession(
            [
                FakeResult(value=self._invitation_row()),
                FakeResult(),
            ],
            flush_exceptions=[integrity_error],
        )
        repo = _invitation_repo(session)

        with pytest.raises(IntegrityError) as exc_info:
            repo.redeem(code="INVITE-CODE", member_id=MEMBER_ID, now=NOW)

        assert exc_info.value is integrity_error
        assert len(session.calls) == 2
        assert session.committed is False

    def test_rejects_invalid_invite_without_context(self):
        session = FakeSession([FakeResult(value=None), FakeResult(value=None)])
        repo = _invitation_repo(session, invite_secret="invite-secret")

        with pytest.raises(AppException) as exc_info:
            repo.redeem(code="missing", member_id=MEMBER_ID, now=NOW)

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
            repo = _invitation_repo(session, invite_secret="invite-secret")

            with pytest.raises(AppException) as exc_info:
                repo.redeem(code="known", member_id=MEMBER_ID, now=NOW)

            assert exc_info.value.error_code == expected_error


class TestIssue:
    """연결 키 발급 — 열린 초대 일괄 폐기 + INSERT + 30초 쿨다운.

    슬롯이 **엔티티를 받게** 됐다(구 `create_store_invitation(store_id, connection_key, …)`).
    그래서 해싱·만료 산정이 호출자(usecase)로 갔고, 여기 남은 것은 게이트 셋과 저장이다.
    """

    def test_happy_path_revokes_prior_owner_invite_then_inserts_entity(self):
        invitation = _issued()
        session = FakeSession(
            [
                FakeResult(value={"status": "ONBOARDING"}),  # stores FOR UPDATE
                FakeResult(value=None),  # rate-limit 최근 발급 없음
                FakeResult(),  # revoke prior owner invitations (Core update)
                FakeResult(),  # insert store_invitations
            ]
        )
        repo = _invitation_repo(session)

        repo.issue(invitation)

        revoke_sql, _ = session.calls[2]
        assert "store_invitations" in revoke_sql.lower()
        assert "revoked_at" in revoke_sql.lower()
        insert_sql = _pg_sql(session.statements[3])
        assert "insert into store_invitations" in insert_sql
        params = _pg_params(session.statements[3])
        assert params["id"] == invitation.id
        assert params["store_id"] == STORE_ID
        assert params["invite_role"] == "owner"
        assert params["code_hash"] == invitation.code_hash
        assert params["created_by_member_id"] is None
        # ⚠️ 엔티티는 `created_at`(앱 시계)을 들고 왔지만 저장 지시는 안 한다 — 30초 쿨다운이
        # `created_at > now() - 30s` 로 **DB 시계끼리** 비교하기 때문이다.
        assert "created_at" not in params
        assert session.committed is True

    def test_drops_attribution_when_member_not_found(self):
        creator_id = uuid4()
        invitation = _issued(created_by=creator_id)
        session = FakeSession(
            [
                FakeResult(value={"status": "ACTIVE"}),
                FakeResult(value=None),
                FakeResult(value=None),  # member_exists — 없음
                FakeResult(),  # revoke
                FakeResult(),  # insert
            ]
        )
        repo = _invitation_repo(session)

        repo.issue(invitation)

        # FK 500 대신 null attribution 으로 낮춘다 — 엔티티 필드를 그대로 옮기면 사라지는 완충.
        assert _pg_params(session.statements[4])["created_by_member_id"] is None
        assert invitation.created_by_member_id == creator_id  # 엔티티는 안 건드린다

    def test_keeps_attribution_when_member_exists(self):
        creator_id = uuid4()
        invitation = _issued(created_by=creator_id)
        session = FakeSession(
            [
                FakeResult(value={"status": "ACTIVE"}),
                FakeResult(value=None),
                FakeResult(value=(1,)),  # member_exists — 있음
                FakeResult(),  # revoke
                FakeResult(),  # insert
            ]
        )
        repo = _invitation_repo(session)

        repo.issue(invitation)

        assert _pg_params(session.statements[4])["created_by_member_id"] == creator_id

    def test_store_not_found_raises(self):
        session = FakeSession([FakeResult(value=None)])
        repo = _invitation_repo(session)

        with pytest.raises(AppException) as exc_info:
            repo.issue(_issued())
        assert exc_info.value.error_code == StoreErrorCode.STORE_NOT_FOUND
        assert len(session.calls) == 1

    def test_store_not_connectable_raises(self):
        session = FakeSession([FakeResult(value={"status": "ARCHIVED"})])
        repo = _invitation_repo(session)

        with pytest.raises(AppException) as exc_info:
            repo.issue(_issued())
        assert exc_info.value.error_code == MemberErrorCode.STORE_NOT_CONNECTABLE

    def test_rate_limited_raises(self):
        session = FakeSession(
            [
                FakeResult(value={"status": "ONBOARDING"}),
                FakeResult(value=(1,)),  # 최근 발급 있음
            ]
        )
        repo = _invitation_repo(session)

        with pytest.raises(AppException) as exc_info:
            repo.issue(_issued())
        assert exc_info.value.error_code == MemberErrorCode.INVITATION_RATE_LIMITED
        # 폐기도 INSERT 도 안 나간다 — 게이트가 그 앞이다.
        assert len(session.calls) == 2


class TestRevoke:
    def test_happy_path_returns_rowcount(self):
        session = FakeSession(
            [
                FakeResult(value=(1,)),  # stores FOR UPDATE existence
                FakeResult(rowcount=1),  # Core update revoke
            ]
        )
        repo = _invitation_repo(session)

        revoked = repo.revoke(store_id=STORE_ID, invite_role=StoreRole.OWNER)

        assert revoked == 1
        update_sql, _ = session.calls[1]
        assert "store_invitations" in update_sql.lower()
        assert session.committed is True

    def test_store_not_found_raises(self):
        session = FakeSession([FakeResult(value=None)])
        repo = _invitation_repo(session)

        with pytest.raises(AppException) as exc_info:
            repo.revoke(store_id=STORE_ID, invite_role=StoreRole.OWNER)
        assert exc_info.value.error_code == StoreErrorCode.STORE_NOT_FOUND


class TestRefreshTokenLifecycle:
    """정본 슬롯(C `create` · R `find`/`find_all` · U `update`)의 Session 상호작용.

    2026-08-02 로 원자 `issue`·`rotate` 가 걷혔다. 그 둘이 갖고 있던 폐기 UPDATE 는
    엔티티 전이(`RefreshToken.revoke` / `.revoke_for_rotation`)가 U 슬롯을 타는 형태로
    올라갔고, 두 문장을 한 트랜잭션에 두는 일은 `UnitOfWork` 가 진다 — 그 조립은 이
    파일이 아니라 `tests/unit/test_auth_usecases.py`(usecase 레벨)와 실 DB 그물이 잰다.

    ⚠️ **여기는 그물의 절반이다.** FakeSession 은 SQL 을 발행하지 않으므로 술어가
    실제로 행을 고르는지·락이 걸리는지·부분 유니크가 지켜지는지를 재지 못한다. 그쪽은
    `tests/integration/test_postgres_auth_repository_db.py`(실 DB)가 진다 — 전환 전에
    그것부터 짠 이유가 이 구별이다("깨져도 초록"을 막는다).
    """

    @staticmethod
    def _token(**overrides) -> RefreshToken:
        fields = dict(
            id=OLD_REFRESH_ID,
            member_id=MEMBER_ID,
            expires_at=NOW + timedelta(days=60),
            revoked_at=None,
            created_at=NOW,
        )
        fields.update(overrides)
        return RefreshToken(**fields)

    def test_create_inserts_the_entity_and_returns_the_returning_row(self):
        stored = {
            "id": OLD_REFRESH_ID,
            "member_id": MEMBER_ID,
            "expires_at": NOW + timedelta(days=60),
            "revoked_at": None,
            "created_at": NOW,
        }
        session = FakeSession([FakeResult(value=stored)])
        repo = _auth_repo(session)

        created = repo.create(self._token())

        insert_sql = _pg_sql(session.statements[0])
        assert insert_sql.startswith("insert into refresh_tokens")
        # ⚠️ **선행 폐기 UPDATE 가 여기 있으면 안 된다.** 그 판정은 엔티티 전이가 지고
        #    (U 슬롯), 이 슬롯은 INSERT 한 문장이다. 문장 수를 재는 이유가 그것이다 —
        #    되돌아오면 `revoked_at` 을 SQL 로 찍는 두 번째 쓰기 경로가 다시 생긴다.
        assert len(session.statements) == 1
        assert "update refresh_tokens" not in insert_sql
        # 시각 둘 다 엔티티 값(앱 시계)이다. `created_at` 은 `server_default now()` 가
        # 있어 안 넣어도 채워지므로, 값을 안 재면 컬럼이 빠져도 초록이 된다.
        assert _pg_params(session.statements[0]) == {
            "id": OLD_REFRESH_ID,
            "member_id": MEMBER_ID,
            "expires_at": NOW + timedelta(days=60),
            "revoked_at": None,
            "created_at": NOW,
        }
        # 반환은 입력 엔티티가 아니라 RETURNING 행으로 재구성한 것이다(정본 C 규칙).
        assert created == RefreshToken(**stored)
        assert session.mapping_terminals == ["one"]
        assert session.committed is True

    def test_find_all_filters_by_member_and_only_adds_the_null_predicate_when_asked(self):
        """3어휘 규약 — `UNSET` 은 술어를 안 걸고 `None` 은 `IS NULL` 을 건다.

        FakeSession 은 술어를 실행하지 않으므로 **컴파일된 SQL** 을 본다. 반환값만 재면
        `revoked_at=UNSET` 인데도 술어가 붙는(또는 그 반대) 변경을 못 잡는다.
        """
        session = FakeSession([FakeResult(value=[]), FakeResult(value=[])])
        repo = _auth_repo(session)

        assert repo.find_all(member_id=MEMBER_ID) == []
        unfiltered = _pg_sql(session.statements[0])
        assert "member_id = %(member_id_1)s" in unfiltered
        assert "revoked_at is null" not in unfiltered
        assert "for update" not in unfiltered  # R 은 잠그지 않는다

        assert repo.find_all(member_id=MEMBER_ID, revoked_at=None) == []
        filtered = _pg_sql(session.statements[1])
        assert "revoked_at is null" in filtered

    def test_find_all_restores_every_row_as_an_entity(self):
        rows = [
            {
                "id": OLD_REFRESH_ID,
                "member_id": MEMBER_ID,
                "expires_at": NOW + timedelta(days=60),
                "revoked_at": None,
                "created_at": NOW,
            }
        ]
        session = FakeSession([FakeResult(value=rows)])
        repo = _auth_repo(session)

        assert repo.find_all(member_id=MEMBER_ID, revoked_at=None) == [self._token()]
        assert session.mapping_terminals == ["all"]

    def test_find_returns_the_entity_when_present(self):
        row = {
            "id": OLD_REFRESH_ID,
            "member_id": MEMBER_ID,
            "expires_at": NOW + timedelta(days=60),
            "revoked_at": None,
            "created_at": NOW,
        }
        session = FakeSession([FakeResult(value=row)])
        repo = _auth_repo(session)

        assert repo.find(OLD_REFRESH_ID) == self._token()
        # 단건 슬롯은 `.one_or_none()` — `.first()` 는 2행을 조용히 삼킨다.
        assert session.mapping_terminals == ["one_or_none"]

    def test_find_returns_the_revoked_row_as_is(self):
        """폐기된 토큰도 그대로 돌려주는 것이 계약이다 — 재사용 탐지가 여기 매달려 있다.

        어댑터가 `revoked_at IS NULL` 술어를 더하면 이 어서션이 아니라 **SQL 검사**가
        먼저 빨개진다(아래). 반환값만 재면 술어 추가를 못 잡는다 — FakeSession 은
        술어를 실행하지 않기 때문이다.
        """
        row = {
            "id": OLD_REFRESH_ID,
            "member_id": MEMBER_ID,
            "expires_at": NOW + timedelta(days=60),
            "revoked_at": NOW,
            "created_at": NOW,
        }
        session = FakeSession([FakeResult(value=row)])
        repo = _auth_repo(session)

        found = repo.find(OLD_REFRESH_ID)

        assert found is not None and found.is_revoked()
        select_sql = _pg_sql(session.statements[0])
        assert "revoked_at is null" not in select_sql
        assert "for update" not in select_sql  # R 은 잠그지 않는다

    def test_find_returns_none_when_absent(self):
        session = FakeSession([FakeResult(value=None)])
        repo = _auth_repo(session)

        assert repo.find(OLD_REFRESH_ID) is None

    def test_update_rejects_an_already_revoked_row_when_the_callback_is_the_rotation_transition(self):
        """구 원자 `rotate` 의 CAS 가 옮겨간 자리 — 콜백이 던지면 UPDATE 가 안 나간다.

        `rowcount != 1` 판정을 엔티티가 지게 되면서, 어댑터 쪽에서 재는 것은 "잠근 행을
        저장값 그대로 복원해 콜백에 먹였는가"와 "콜백이 던지면 되쓰지 않는가" 둘이다.
        경쟁이 실제로 직렬화되는지는 실 DB 그물이 잰다.
        """
        stored = {
            "id": OLD_REFRESH_ID,
            "member_id": MEMBER_ID,
            "expires_at": NOW + timedelta(days=60),
            "revoked_at": NOW,
            "created_at": NOW,
        }
        session = FakeSession([FakeResult(value=stored)])
        repo = _auth_repo(session)

        with pytest.raises(AppException) as exc_info:
            repo.update(OLD_REFRESH_ID, lambda token: token.revoke_for_rotation(now=NOW))

        assert exc_info.value.error_code == AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED
        # 잠그는 SELECT 하나만 나갔다 — 되쓰기가 발행되지 않았고 커밋도 없다.
        assert len(session.statements) == 1
        assert "for update" in _pg_sql(session.statements[0])
        assert session.committed is False

    def test_update_locks_restores_mutates_then_writes_every_column_but_the_id(self):
        stored = {
            "id": OLD_REFRESH_ID,
            "member_id": MEMBER_ID,
            "expires_at": NOW + timedelta(days=60),
            "revoked_at": None,
            "created_at": NOW,
        }
        returned = {**stored, "revoked_at": NOW + timedelta(days=1)}
        session = FakeSession([FakeResult(value=stored), FakeResult(value=returned)])
        repo = _auth_repo(session)
        seen: list[RefreshToken] = []

        def mutate(token: RefreshToken) -> None:
            seen.append(token.model_copy(deep=True))
            token.revoke(now=NOW + timedelta(days=1))

        result = repo.update(OLD_REFRESH_ID, mutate)

        # (1) 잠그는 SELECT.
        lock_sql = _pg_sql(session.statements[0])
        assert "for update" in lock_sql
        # (2) 복원은 저장값 그대로 — 콜백이 본 것이 곧 저장된 행이다.
        assert seen == [RefreshToken(**stored)]
        # (4) 통짜 UPDATE 는 식별자를 뺀 네 컬럼을 전부 적는다(키 집합 자체는
        #     tests/unit/test_orm_conventions.py 의 드리프트 래칫이 스키마와 맞댄다).
        update_params = _pg_params(session.statements[1])
        assert update_params["revoked_at"] == NOW + timedelta(days=1)
        assert update_params["created_at"] == NOW
        assert update_params["member_id"] == MEMBER_ID
        # (5) 반환은 RETURNING 행으로 재구성한 엔티티.
        assert result == RefreshToken(**returned)
        assert session.committed is True

    def test_update_is_idempotent_because_the_restored_entity_keeps_the_first_revoked_at(self):
        """구 `coalesce(revoked_at, now())` 의 자리를 락 + 엔티티가 대신한다.

        두 번째 폐기가 와도 (2)의 복원이 이미 채워진 `revoked_at` 을 들고 오므로
        `RefreshToken.revoke()` 가 no-op 이 되고, 통짜 UPDATE 는 최초 시각을 되쓴다.
        """
        first_revoked = NOW + timedelta(days=1)
        stored = {
            "id": OLD_REFRESH_ID,
            "member_id": MEMBER_ID,
            "expires_at": NOW + timedelta(days=60),
            "revoked_at": first_revoked,
            "created_at": NOW,
        }
        session = FakeSession([FakeResult(value=stored), FakeResult(value=stored)])
        repo = _auth_repo(session)

        repo.update(OLD_REFRESH_ID, lambda token: token.revoke(now=NOW + timedelta(days=5)))

        assert _pg_params(session.statements[1])["revoked_at"] == first_revoked

    def test_update_raises_token_invalid_when_the_row_is_gone(self):
        session = FakeSession([FakeResult(value=None)])
        repo = _auth_repo(session)

        with pytest.raises(AppException) as exc_info:
            repo.update(OLD_REFRESH_ID, lambda token: token.revoke(now=NOW))

        # 구 `revoke_refresh_token` 의 0행 무음이 사라진 자리. 코드를 `find` 가 None 일
        # 때와 같게 맞춰 로그아웃의 wire 계약(401)을 보존한다.
        assert exc_info.value.error_code == AuthErrorCode.AUTH_TOKEN_INVALID
        assert session.committed is False


def test_membership_context_select_orders_by_first_joined_membership():
    """활성 멤버십이 여럿일 때 뽑을 순서를 SQL 이 못박고 있는지 확인한다.

    래칫이다. 20260728_0001 로 "한 회원 = 활성 매장 1곳" 제약을 걷어내면서 활성 멤버십이 여럿일
    수 있게 됐는데, 그때까지 이 조회는 `order_by` 없는 `limit(1)` 이라 같은 회원이 로그인할 때마다
    다른 매장 세션을 받을 수 있었다.

    통합 테스트(`test_multi_store_member_gets_the_first_joined_store`)는 정렬 **방향**이 뒤집히는
    것은 잡지만, 정렬을 통째로 지우면 운에 따라 통과한다 — 비결정이라 그렇다. 그래서 SQL 문자열
    자체를 여기서 못박는다. 둘이 짝이다.
    """
    from app.core.adapters.outbound.persistence.auth_membership_context import (
        _membership_context_select,
    )

    sql = _pg_sql(_membership_context_select(MEMBER_ID))

    assert "order by" in sql, "정렬이 없으면 어느 매장이 뽑힐지 결정 불능이다"
    order_clause = sql.split("order by", 1)[1]
    assert "memberships.created_at" in order_clause
    # asc 는 기본값이라 컴파일된 SQL 에 안 실린다 — desc 가 없다는 것으로 오름차순을 확인한다.
    assert "desc" not in order_clause, "가장 먼저 소속된 매장이어야 한다(최근순 아님)"
