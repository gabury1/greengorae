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
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app.common.error import AppException, AuthErrorCode, DashboardErrorCode
from app.core.adapters.outbound.persistence.orm.auth import (
    RefreshToken as RefreshTokenEntity,
    StoreInvitation as StoreInvitationEntity,
)
from app.core.adapters.outbound.persistence.orm.dashboard_user import Membership as MembershipEntity
from app.core.adapters.outbound.persistence.postgres_auth_repository import PostgresAuthRepository
from app.core.ports.auth_repository import AuthMember, AuthMembershipContext, AuthRefreshToken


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
        self.added: list[Any] = []
        self.committed = False
        self.flush_count = 0
        self._flush_exceptions = list(flush_exceptions or [])

    def execute(self, statement, params: dict[str, Any] | None = None) -> FakeResult:
        self.calls.append((str(statement), params))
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
) -> dict[str, Any]:
    return {
        "member_id": MEMBER_ID,
        "member_email": "member@example.com",
        "member_name": "Tempio Member",
        "member_oauth_provider": "kakao",
        "member_status": "active",
        "member_withdrawn_at": None,
        "store_id": STORE_ID,
        "store_name": "Tempio Store",
        "store_address": "Seoul",
        "store_status": store_status,
        "membership_id": MEMBERSHIP_ID,
        "membership_member_id": MEMBER_ID,
        "membership_store_id": STORE_ID,
        "membership_store_role": store_role,
        "membership_status": "active",
    }


def _repo(session: FakeSession, *, invite_secret: str = "secret") -> PostgresAuthRepository:
    return PostgresAuthRepository(FakeSessionFactory(session), invite_code_hash_secret=invite_secret)


def test_constructor_rejects_empty_invite_hash_secret():
    session = FakeSession([])
    with pytest.raises(AppException) as exc_info:
        PostgresAuthRepository(FakeSessionFactory(session), invite_code_hash_secret="")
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
            email="member@example.com",
            name="Tempio Member",
        )

        assert member == AuthMember(
            id=MEMBER_ID,
            email="member@example.com",
            name="Tempio Member",
            oauth_provider="kakao",
            status="active",
            withdrawn_at=None,
        )
        advisory_sql, _ = session.calls[0]
        assert "pg_advisory_xact_lock" in advisory_sql
        cte_sql, params = session.calls[1]
        assert "on conflict (oauth_provider, oauth_subject)" in cte_sql.lower()
        assert "claimed as" in cte_sql.lower()
        assert params["email_normalized"] == "member@example.com"
        assert params["can_claim_pending"] is False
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
            email=None,
            name=None,
        )

        assert member.id == MEMBER_ID
        assert len(session.calls) == 1
        sql, params = session.calls[0]
        assert "pg_advisory_xact_lock" not in sql.lower()
        assert params["email_normalized"] is None
        assert params["pending_subject"] is None
        assert params["insert_name"] == "사용자"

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
            email=" Member@Example.COM ",
            name="Google Member",
            email_verified=True,
        )

        assert member.id == MEMBER_ID
        _, params = session.calls[1]
        assert params["email_normalized"] == "member@example.com"
        assert params["pending_subject"] == "pending:member@example.com"
        assert params["can_claim_pending"] is True


class TestFindActiveMembershipContext:
    def test_by_member_id_maps_row_to_context(self):
        session = FakeSession([FakeResult(value=membership_context_row(store_status="ONBOARDING"))])
        repo = _repo(session)

        context = repo.find_active_membership_context_by_member_id(MEMBER_ID)

        assert isinstance(context, AuthMembershipContext)
        assert context.member.id == MEMBER_ID
        assert context.store.status == "ONBOARDING"
        sql, params = session.calls[0]
        assert "memberships mship" in sql.lower()
        assert "mship.status = 'active'" in sql.lower()
        assert params == {"member_id": MEMBER_ID}

    def test_by_member_and_store_id_filters_store(self):
        session = FakeSession([FakeResult(value=membership_context_row(store_status="ACTIVE"))])
        repo = _repo(session)

        context = repo.find_active_membership_context_by_member_id_and_store_id(MEMBER_ID, STORE_ID)

        assert context is not None
        assert context.store.id == STORE_ID
        sql, params = session.calls[0]
        assert "mship.store_id = :store_id" in sql.lower()
        assert params == {"member_id": MEMBER_ID, "store_id": STORE_ID}

    def test_returns_none_when_no_active_membership(self):
        session = FakeSession([FakeResult(value=None)])
        repo = _repo(session)

        assert repo.find_active_membership_context_by_member_id(MEMBER_ID) is None


def test_ensure_dev_membership_context_upserts_seed_rows_then_selects_context():
    results = [FakeResult() for _ in range(14)] + [FakeResult(value=membership_context_row())]
    session = FakeSession(results)
    repo = _repo(session)

    context = repo.ensure_dev_membership_context()

    assert isinstance(context, AuthMembershipContext)
    assert context.member.id == MEMBER_ID
    sql = "\n---\n".join(call[0].lower() for call in session.calls)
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
    assert any(call[1] is not None and call[1].get("feedback_type") == "PAUSE_AUTOMATION" for call in session.calls)
    assert "from memberships mship" in sql
    assert len(session.calls) == 15
    assert session.committed is True


class TestUseInvitationToCreateMembership:
    def _invitation_row(self, *, invite_role: str = "manager") -> dict[str, Any]:
        return {
            "invitation_id": INVITATION_ID,
            "invite_role": invite_role,
            "member_id": MEMBER_ID,
            "member_email": "member@example.com",
            "member_name": "Member",
            "member_oauth_provider": "kakao",
            "member_status": "active",
            "member_withdrawn_at": None,
            "store_id": STORE_ID,
            "store_name": "Store",
            "store_address": "Address",
            "store_status": "ACTIVE",
        }

    def test_happy_path_adds_membership_entity_and_marks_invitation_used(self, monkeypatch):
        monkeypatch.setattr(
            "app.core.adapters.outbound.persistence.postgres_auth_repository.uuid7",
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
        assert isinstance(added, MembershipEntity)
        assert added.id == MEMBERSHIP_ID
        assert added.member_id == MEMBER_ID
        assert added.store_id == STORE_ID
        assert added.store_role == "manager"
        assert added.status == "active"
        # 초대 소진 표시는 StoreInvitation 엔티티 대상 Core update()로 나간다.
        update_sql, _ = session.calls[1]
        assert "store_invitations" in update_sql.lower()
        assert "used_at" in update_sql.lower()
        assert session.flush_count == 1
        assert session.committed is True

    def test_owner_invitation_creates_owner_membership(self, monkeypatch):
        monkeypatch.setattr(
            "app.core.adapters.outbound.persistence.postgres_auth_repository.uuid7",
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
            "app.core.adapters.outbound.persistence.postgres_auth_repository.uuid7",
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
            "app.core.adapters.outbound.persistence.postgres_auth_repository.uuid7",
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
                    value={
                        "expires_at": datetime.now(timezone.utc) + timedelta(days=1),
                        "revoked_at": None,
                        "used_at": None,
                        "store_status": "ACTIVE",
                        "member_status": "active",
                        "member_withdrawn_at": None,
                    }
                ),
                FakeResult(value={"active_membership_exists": True}),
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
        cases = [
            (
                {
                    "expires_at": datetime.now(timezone.utc) + timedelta(days=1),
                    "revoked_at": datetime.now(timezone.utc),
                    "used_at": None,
                    "store_status": "ACTIVE",
                    "member_status": "active",
                    "member_withdrawn_at": None,
                },
                AuthErrorCode.AUTH_INVITE_REVOKED,
            ),
            (
                {
                    "expires_at": datetime.now(timezone.utc) + timedelta(days=1),
                    "revoked_at": None,
                    "used_at": datetime.now(timezone.utc),
                    "store_status": "ACTIVE",
                    "member_status": "active",
                    "member_withdrawn_at": None,
                },
                AuthErrorCode.AUTH_INVITE_ALREADY_USED,
            ),
            (
                {
                    "expires_at": expired_at,
                    "revoked_at": None,
                    "used_at": None,
                    "store_status": "ACTIVE",
                    "member_status": "active",
                    "member_withdrawn_at": None,
                },
                AuthErrorCode.AUTH_INVITE_EXPIRED,
            ),
            (
                {
                    "expires_at": datetime.now(timezone.utc) + timedelta(days=1),
                    "revoked_at": None,
                    "used_at": None,
                    "store_status": "INACTIVE",
                    "member_status": "active",
                    "member_withdrawn_at": None,
                },
                AuthErrorCode.AUTH_STORE_NOT_ACTIVE,
            ),
            (
                {
                    "expires_at": datetime.now(timezone.utc) + timedelta(days=1),
                    "revoked_at": None,
                    "used_at": None,
                    "store_status": "ACTIVE",
                    "member_status": "suspended",
                    "member_withdrawn_at": None,
                },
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
            "app.core.adapters.outbound.persistence.postgres_auth_repository.uuid7",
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
        assert isinstance(added, StoreInvitationEntity)
        assert added.id == invitation_id
        assert added.store_id == STORE_ID
        assert added.invite_role == "owner"
        assert added.created_by_member_id is None
        assert session.committed is True

    def test_drops_attribution_when_member_not_found(self, monkeypatch):
        monkeypatch.setattr(
            "app.core.adapters.outbound.persistence.postgres_auth_repository.uuid7",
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
        repo = _repo(session)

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
        assert isinstance(added, RefreshTokenEntity)
        assert added.id == OLD_REFRESH_ID
        assert added.member_id == MEMBER_ID
        assert session.committed is True

    def test_find_returns_token_when_present(self):
        expires_at = datetime.now(timezone.utc) + timedelta(days=60)
        entity = RefreshTokenEntity(id=OLD_REFRESH_ID, member_id=MEMBER_ID, expires_at=expires_at)
        session = FakeSession([FakeResult(value=entity)])
        repo = _repo(session)

        found = repo.find_refresh_token(OLD_REFRESH_ID)

        assert found == AuthRefreshToken(
            id=OLD_REFRESH_ID,
            member_id=MEMBER_ID,
            expires_at=expires_at,
            revoked_at=None,
        )

    def test_find_returns_none_when_absent(self):
        session = FakeSession([FakeResult(value=None)])
        repo = _repo(session)

        assert repo.find_refresh_token(OLD_REFRESH_ID) is None

    def test_rotate_revokes_current_then_adds_next(self):
        expires_at = datetime.now(timezone.utc) + timedelta(days=60)
        session = FakeSession([FakeResult(rowcount=1)])
        repo = _repo(session)

        rotated = repo.rotate_refresh_token(OLD_REFRESH_ID, NEW_REFRESH_ID, MEMBER_ID, expires_at)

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
        repo = _repo(session)

        with pytest.raises(AppException) as exc_info:
            repo.rotate_refresh_token(OLD_REFRESH_ID, NEW_REFRESH_ID, MEMBER_ID, expires_at)

        assert exc_info.value.error_code == AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED
        assert session.added == []
        assert session.committed is False

    def test_revoke_issues_coalesce_update(self):
        session = FakeSession([FakeResult()])
        repo = _repo(session)

        repo.revoke_refresh_token(NEW_REFRESH_ID)

        sql, _ = session.calls[0]
        assert "refresh_tokens" in sql.lower()
        assert session.committed is True
