from __future__ import annotations

import hmac
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.sql.elements import TextClause

from app.common.error import AppException, AuthErrorCode
from app.core.ports.auth_repository import (
    AuthMember,
    AuthMembershipContext,
    AuthRefreshToken,
)
from app.core.adapters.outbound.persistence.postgres_auth_repository import PostgresAuthRepository


MEMBER_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a67")
STORE_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a68")
MEMBERSHIP_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a69")
INVITATION_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a70")
OLD_REFRESH_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a71")
NEW_REFRESH_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a72")


class FakeResult:
    def __init__(self, row: dict[str, Any] | None = None, rowcount: int = 1):
        self.row = row
        self.rowcount = rowcount

    def mappings(self) -> FakeResult:
        return self

    def first(self) -> dict[str, Any] | None:
        return self.row


class FakeConnection:
    def __init__(self, engine: FakeEngine):
        self.engine = engine

    def execute(self, statement: TextClause, params: dict[str, Any] | None = None) -> FakeResult:
        sql = str(statement)
        self.engine.calls.append((sql, params or {}))
        if self.engine.exceptions:
            exc = self.engine.exceptions.pop(0)
            if exc is not None:
                raise exc
        lowered = sql.lower()
        is_advisory_lock = "pg_advisory_xact_lock" in lowered
        has_row = (
            not is_advisory_lock
            and lowered.lstrip().startswith(("select", "insert", "with"))
            and ("returning" in lowered or lowered.lstrip().startswith(("select", "with")))
        )
        row = self.engine.rows.pop(0) if has_row and self.engine.rows else None
        rowcount = self.engine.rowcounts.pop(0) if lowered.lstrip().startswith("update") and self.engine.rowcounts else 1
        return FakeResult(row, rowcount=rowcount)

    def __enter__(self) -> FakeConnection:
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        return None


class FakeEngine:
    def __init__(
        self,
        rows: list[dict[str, Any] | None] | None = None,
        rowcounts: list[int] | None = None,
        exceptions: list[Exception | None] | None = None,
    ):
        self.rows = rows or []
        self.rowcounts = rowcounts or []
        self.exceptions = exceptions or []
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.begin_count = 0
        self.connect_count = 0

    def begin(self) -> FakeConnection:
        self.begin_count += 1
        return FakeConnection(self)

    def connect(self) -> FakeConnection:
        self.connect_count += 1
        return FakeConnection(self)


class FakeDiag:
    def __init__(self, constraint_name: str):
        self.constraint_name = constraint_name


class FakeOrigWithDiag(Exception):
    def __init__(self, constraint_name: str):
        super().__init__("database constraint failure")
        self.diag = FakeDiag(constraint_name)


def test_find_or_create_member_by_oauth_upserts_by_oauth_identity(monkeypatch):
    engine = FakeEngine(
        [
            {
                "id": MEMBER_ID,
                "email": "member@example.com",
                "name": "Tempio Member",
                "oauth_provider": "kakao",
                "status": "active",
                "withdrawn_at": None,
            }
        ]
    )
    monkeypatch.setattr(
        "app.core.adapters.outbound.persistence.postgres_auth_repository.create_engine",
        lambda *args, **kwargs: engine,
    )
    repo = PostgresAuthRepository("postgresql://tempio", invite_code_hash_secret="secret")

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
    lock_sql, lock_params = engine.calls[0]
    assert "pg_advisory_xact_lock" in lock_sql.lower()
    assert lock_params == {"email": "member@example.com"}
    sql, params = engine.calls[1]
    assert "on conflict (oauth_provider, oauth_subject)" in sql.lower()
    assert "claimed as" in sql.lower()
    assert params == {
        "id": params["id"],
        "oauth_provider": "kakao",
        "oauth_subject": "oauth-subject-1",
        "email": "member@example.com",
        "email_normalized": "member@example.com",
        "pending_subject": "pending:member@example.com",
        "can_claim_pending": False,
        "name": "Tempio Member",
        "insert_name": "Tempio Member",
    }
    assert engine.begin_count == 1


def test_find_or_create_member_by_oauth_without_email_does_not_take_email_lock(monkeypatch):
    engine = FakeEngine(
        [
            {
                "id": MEMBER_ID,
                "email": None,
                "name": "사용자",
                "oauth_provider": "apple",
                "status": "active",
                "withdrawn_at": None,
            }
        ]
    )
    monkeypatch.setattr(
        "app.core.adapters.outbound.persistence.postgres_auth_repository.create_engine",
        lambda *args, **kwargs: engine,
    )
    repo = PostgresAuthRepository("postgresql://tempio", invite_code_hash_secret="secret")

    member = repo.find_or_create_member_by_oauth(
        oauth_provider="apple",
        oauth_subject="apple-subject-no-email",
        email=None,
        name=None,
    )

    assert member == AuthMember(
        id=MEMBER_ID,
        email=None,
        name="사용자",
        oauth_provider="apple",
        status="active",
        withdrawn_at=None,
    )
    sql, params = engine.calls[0]
    lowered = sql.lower()
    assert "pg_advisory_xact_lock" not in lowered
    assert "on conflict (oauth_provider, oauth_subject)" in lowered
    assert params == {
        "id": params["id"],
        "oauth_provider": "apple",
        "oauth_subject": "apple-subject-no-email",
        "email": None,
        "email_normalized": None,
        "pending_subject": None,
        "can_claim_pending": False,
        "name": None,
        "insert_name": "사용자",
    }
    assert engine.begin_count == 1


def test_find_or_create_member_by_oauth_can_claim_verified_pending_email(monkeypatch):
    engine = FakeEngine(
        [
            {
                "id": MEMBER_ID,
                "email": "member@example.com",
                "name": "Pending Member",
                "oauth_provider": "google",
                "status": "active",
                "withdrawn_at": None,
            }
        ]
    )
    monkeypatch.setattr(
        "app.core.adapters.outbound.persistence.postgres_auth_repository.create_engine",
        lambda *args, **kwargs: engine,
    )
    repo = PostgresAuthRepository("postgresql://tempio", invite_code_hash_secret="secret")

    member = repo.find_or_create_member_by_oauth(
        oauth_provider="google",
        oauth_subject="google-subject-1",
        email=" Member@Example.COM ",
        name="Google Member",
        email_verified=True,
    )

    assert member.id == MEMBER_ID
    lock_sql, lock_params = engine.calls[0]
    assert "pg_advisory_xact_lock" in lock_sql.lower()
    assert lock_params == {"email": "member@example.com"}
    sql, params = engine.calls[1]
    lowered = sql.lower()
    assert "set oauth_provider = :oauth_provider" in lowered
    assert "pending.oauth_subject = :pending_subject" in lowered
    assert "pending.is_platform_admin = false" in lowered
    assert "pending.status = 'active'" in lowered
    assert "pending.withdrawn_at is null" in lowered
    assert params["email"] == "member@example.com"
    assert params["email_normalized"] == "member@example.com"
    assert params["pending_subject"] == "pending:member@example.com"
    assert params["can_claim_pending"] is True


def test_find_active_membership_context_returns_store_status_for_usecase(monkeypatch):
    engine = FakeEngine([membership_context_row(store_status="ONBOARDING")])
    monkeypatch.setattr(
        "app.core.adapters.outbound.persistence.postgres_auth_repository.create_engine",
        lambda *args, **kwargs: engine,
    )
    repo = PostgresAuthRepository("postgresql://tempio", invite_code_hash_secret="secret")

    context = repo.find_active_membership_context_by_member_id(MEMBER_ID)

    assert isinstance(context, AuthMembershipContext)
    assert context.member.id == MEMBER_ID
    assert context.member.status == "active"
    assert context.member.withdrawn_at is None
    assert context.store.id == STORE_ID
    assert context.store.status == "ONBOARDING"
    assert context.membership.status == "active"
    sql, params = engine.calls[0]
    lowered = sql.lower()
    assert "memberships mship" in lowered
    assert "mship.status = 'active'" in lowered
    assert "m.status = 'active'" in lowered
    assert "m.withdrawn_at is null" in lowered
    assert "s.status" in lowered
    assert params == {"member_id": MEMBER_ID}
    assert engine.connect_count == 1


def test_find_active_membership_context_by_member_and_store_id_filters_store(monkeypatch):
    engine = FakeEngine([membership_context_row(store_status="ACTIVE")])
    monkeypatch.setattr(
        "app.core.adapters.outbound.persistence.postgres_auth_repository.create_engine",
        lambda *args, **kwargs: engine,
    )
    repo = PostgresAuthRepository("postgresql://tempio", invite_code_hash_secret="secret")

    context = repo.find_active_membership_context_by_member_id_and_store_id(MEMBER_ID, STORE_ID)

    assert isinstance(context, AuthMembershipContext)
    assert context.member.id == MEMBER_ID
    assert context.store.id == STORE_ID
    sql, params = engine.calls[0]
    lowered = sql.lower()
    assert "mship.member_id = :member_id" in lowered
    assert "mship.store_id = :store_id" in lowered
    assert "mship.status = 'active'" in lowered
    assert "m.status = 'active'" in lowered
    assert "m.withdrawn_at is null" in lowered
    assert params == {"member_id": MEMBER_ID, "store_id": STORE_ID}
    assert engine.connect_count == 1


def test_ensure_dev_membership_context_upserts_seed_rows_then_selects_context(monkeypatch):
    engine = FakeEngine([membership_context_row()])
    monkeypatch.setattr(
        "app.core.adapters.outbound.persistence.postgres_auth_repository.create_engine",
        lambda *args, **kwargs: engine,
    )
    repo = PostgresAuthRepository("postgresql://tempio", invite_code_hash_secret="secret")

    context = repo.ensure_dev_membership_context()

    assert isinstance(context, AuthMembershipContext)
    assert context.member.id == MEMBER_ID
    sql = "\n---\n".join(call[0].lower() for call in engine.calls)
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
    assert "'acked'" in sql
    assert any(call[1].get("feedback_type") == "PAUSE_AUTOMATION" for call in engine.calls)
    assert "from memberships mship" in sql
    assert len(engine.calls) == 15
    assert engine.begin_count == 1


def test_use_invitation_to_create_membership_hashes_normalized_code_and_uses_transaction(
    monkeypatch,
):
    engine = FakeEngine(
        [
            membership_context_row(store_role="manager"),
            {
                "id": MEMBERSHIP_ID,
                "member_id": MEMBER_ID,
                "store_id": STORE_ID,
                "store_role": "manager",
                "status": "active",
            },
        ]
    )
    monkeypatch.setattr(
        "app.core.adapters.outbound.persistence.postgres_auth_repository.create_engine",
        lambda *args, **kwargs: engine,
    )
    repo = PostgresAuthRepository("postgresql://tempio", invite_code_hash_secret="invite-secret")

    context = repo.use_invitation_to_create_membership(MEMBER_ID, "  AbC-123  ")

    assert context.store.id == STORE_ID
    assert context.membership.store_role == "manager"
    expected_hash = hmac.digest(b"invite-secret", b"abc-123", "sha256").hex()
    sql = "\n".join(call[0].lower() for call in engine.calls)
    params = engine.calls[0][1]
    assert "store_invitations" in sql
    assert "revoked_at is null" in sql
    assert "used_at is null" in sql
    assert "expires_at >= now()" in sql
    assert "s.status in ('active', 'onboarding')" in sql
    assert "m.status = 'active'" in sql
    assert "m.withdrawn_at is null" in sql
    assert "insert into memberships" in sql
    assert "used_at = now()" in sql
    assert params["member_id"] == MEMBER_ID
    assert params["code_hash"] == expected_hash
    assert engine.begin_count == 1


def test_use_owner_invitation_keeps_existing_owner_when_creating_membership(monkeypatch):
    engine = FakeEngine(
        [
            membership_context_row(store_role="owner"),
            {
                "id": MEMBERSHIP_ID,
                "member_id": MEMBER_ID,
                "store_id": STORE_ID,
                "store_role": "owner",
                "status": "active",
            },
        ]
    )
    monkeypatch.setattr(
        "app.core.adapters.outbound.persistence.postgres_auth_repository.create_engine",
        lambda *args, **kwargs: engine,
    )
    repo = PostgresAuthRepository("postgresql://tempio", invite_code_hash_secret="invite-secret")

    context = repo.use_invitation_to_create_membership(MEMBER_ID, "owner-code")

    assert context.membership.store_role == "owner"
    sql = "\n".join(call[0].lower() for call in engine.calls)
    assert "set store_role = 'manager'" not in sql


def test_use_invitation_to_create_membership_rejects_member_with_existing_active_membership(monkeypatch):
    engine = FakeEngine(
        [
            None,
            {
                "expires_at": datetime.now(timezone.utc) + timedelta(days=1),
                "revoked_at": None,
                "used_at": None,
                "store_status": "ACTIVE",
                "member_status": "active",
                "member_withdrawn_at": None,
            },
            {"active_membership_exists": True},
        ]
    )
    monkeypatch.setattr(
        "app.core.adapters.outbound.persistence.postgres_auth_repository.create_engine",
        lambda *args, **kwargs: engine,
    )
    repo = PostgresAuthRepository("postgresql://tempio", invite_code_hash_secret="invite-secret")

    try:
        repo.use_invitation_to_create_membership(MEMBER_ID, "invite-code")
    except AppException as exc:
        assert exc.error_code == AuthErrorCode.AUTH_MEMBER_ALREADY_HAS_STORE
    else:
        raise AssertionError("expected AUTH_MEMBER_ALREADY_HAS_STORE")

    sql = "\n".join(call[0].lower() for call in engine.calls)
    assert "not exists" in sql
    assert "existing.member_id = :member_id" in sql
    assert "existing.status = 'active'" in sql


def test_use_invitation_maps_membership_unique_race_to_member_already_has_store(monkeypatch):
    invitation_row = {
        "invitation_id": INVITATION_ID,
        "invite_role": "staff",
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
    engine = FakeEngine(
        rows=[invitation_row],
        exceptions=[
            None,
            IntegrityError(
                "insert memberships",
                {},
                Exception("uq_memberships_active_member_one_store"),
            ),
        ],
    )
    monkeypatch.setattr(
        "app.core.adapters.outbound.persistence.postgres_auth_repository.create_engine",
        lambda *args, **kwargs: engine,
    )
    repo = PostgresAuthRepository("postgresql://tempio", invite_code_hash_secret="secret")
    monkeypatch.setattr(repo, "_hash_invite_code", lambda code: "hash")

    with pytest.raises(AppException) as exc_info:
        repo.use_invitation_to_create_membership(MEMBER_ID, "INVITE-CODE")

    assert exc_info.value.error_code == AuthErrorCode.AUTH_MEMBER_ALREADY_HAS_STORE
    assert isinstance(exc_info.value.__cause__, IntegrityError)
    assert "insert into memberships" in engine.calls[1][0].lower()
    assert all("used_at = now()" not in sql.lower() for sql, _ in engine.calls)


def test_use_invitation_reraises_unexpected_membership_insert_integrity_error(monkeypatch):
    invitation_row = {
        "invitation_id": INVITATION_ID,
        "invite_role": "staff",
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
    integrity_error = IntegrityError(
        "insert memberships",
        {},
        FakeOrigWithDiag("fk_memberships_store_id_stores"),
    )
    engine = FakeEngine(
        rows=[invitation_row],
        exceptions=[
            None,
            integrity_error,
        ],
    )
    monkeypatch.setattr(
        "app.core.adapters.outbound.persistence.postgres_auth_repository.create_engine",
        lambda *args, **kwargs: engine,
    )
    repo = PostgresAuthRepository("postgresql://tempio", invite_code_hash_secret="secret")
    monkeypatch.setattr(repo, "_hash_invite_code", lambda code: "hash")

    with pytest.raises(IntegrityError) as exc_info:
        repo.use_invitation_to_create_membership(MEMBER_ID, "INVITE-CODE")

    assert exc_info.value is integrity_error
    assert "insert into memberships" in engine.calls[1][0].lower()
    assert all("used_at = now()" not in sql.lower() for sql, _ in engine.calls)


def test_constructor_rejects_empty_invite_hash_secret(monkeypatch):
    monkeypatch.setattr(
        "app.core.adapters.outbound.persistence.postgres_auth_repository.create_engine",
        lambda *args, **kwargs: FakeEngine(),
    )

    try:
        PostgresAuthRepository("postgresql://tempio", invite_code_hash_secret="")
    except AppException as exc:
        assert exc.error_code == AuthErrorCode.AUTH_CONFIG_NOT_READY
    else:
        raise AssertionError("expected AUTH_CONFIG_NOT_READY")


def test_use_invitation_to_create_membership_rejects_invalid_invite_without_context(monkeypatch):
    engine = FakeEngine([None])
    monkeypatch.setattr(
        "app.core.adapters.outbound.persistence.postgres_auth_repository.create_engine",
        lambda *args, **kwargs: engine,
    )
    repo = PostgresAuthRepository("postgresql://tempio", invite_code_hash_secret="invite-secret")

    try:
        repo.use_invitation_to_create_membership(MEMBER_ID, "missing")
    except AppException as exc:
        assert exc.error_code == AuthErrorCode.AUTH_INVITE_INVALID
    else:
        raise AssertionError("expected AUTH_INVITE_INVALID")


def test_use_invitation_to_create_membership_maps_invite_state_errors(monkeypatch):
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
        engine = FakeEngine([None, state_row])
        monkeypatch.setattr(
            "app.core.adapters.outbound.persistence.postgres_auth_repository.create_engine",
            lambda *args, **kwargs: engine,
        )
        repo = PostgresAuthRepository("postgresql://tempio", invite_code_hash_secret="invite-secret")

        try:
            repo.use_invitation_to_create_membership(MEMBER_ID, "known")
        except AppException as exc:
            assert exc.error_code == expected_error
        else:
            raise AssertionError(f"expected {expected_error}")


def test_refresh_token_lifecycle_creates_finds_rotates_and_revokes(monkeypatch):
    expires_at = datetime.now(timezone.utc) + timedelta(days=60)
    engine = FakeEngine(
        [
            refresh_token_row(OLD_REFRESH_ID, expires_at),
            refresh_token_row(OLD_REFRESH_ID, expires_at),
            refresh_token_row(NEW_REFRESH_ID, expires_at),
            refresh_token_row(NEW_REFRESH_ID, expires_at, revoked_at=datetime.now(timezone.utc)),
        ]
    )
    monkeypatch.setattr(
        "app.core.adapters.outbound.persistence.postgres_auth_repository.create_engine",
        lambda *args, **kwargs: engine,
    )
    repo = PostgresAuthRepository("postgresql://tempio", invite_code_hash_secret="secret")

    created = repo.create_refresh_token(OLD_REFRESH_ID, MEMBER_ID, expires_at)
    found = repo.find_refresh_token(OLD_REFRESH_ID)
    rotated = repo.rotate_refresh_token(OLD_REFRESH_ID, NEW_REFRESH_ID, MEMBER_ID, expires_at)
    repo.revoke_refresh_token(NEW_REFRESH_ID)

    assert created == AuthRefreshToken(
        id=OLD_REFRESH_ID,
        member_id=MEMBER_ID,
        expires_at=expires_at,
        revoked_at=None,
    )
    assert found == created
    assert rotated == AuthRefreshToken(
        id=NEW_REFRESH_ID,
        member_id=MEMBER_ID,
        expires_at=expires_at,
        revoked_at=None,
    )
    sql = "\n".join(call[0].lower() for call in engine.calls)
    assert "insert into refresh_tokens" in sql
    assert "from refresh_tokens" in sql
    assert "set revoked_at = now()" in sql
    assert "where member_id = :member_id" in sql
    assert engine.begin_count == 3
    assert engine.connect_count == 1


def test_rotate_refresh_token_fails_when_current_token_was_not_revoked(monkeypatch):
    expires_at = datetime.now(timezone.utc) + timedelta(days=60)
    engine = FakeEngine(rowcounts=[0])
    monkeypatch.setattr(
        "app.core.adapters.outbound.persistence.postgres_auth_repository.create_engine",
        lambda *args, **kwargs: engine,
    )
    repo = PostgresAuthRepository("postgresql://tempio", invite_code_hash_secret="secret")

    try:
        repo.rotate_refresh_token(OLD_REFRESH_ID, NEW_REFRESH_ID, MEMBER_ID, expires_at)
    except AppException as exc:
        assert exc.error_code == AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED
    else:
        raise AssertionError("expected AUTH_REFRESH_TOKEN_REVOKED")

    sql = "\n".join(call[0].lower() for call in engine.calls)
    assert "update refresh_tokens" in sql
    assert "insert into refresh_tokens" not in sql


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
        "invitation_id": INVITATION_ID,
        "invite_role": store_role,
        "invitation_store_id": STORE_ID,
        "invitation_invite_role": store_role,
        "invitation_expires_at": datetime.now(timezone.utc) + timedelta(days=1),
        "invitation_revoked_at": None,
        "invitation_used_at": None,
    }


def refresh_token_row(
    token_id: UUID,
    expires_at: datetime,
    *,
    revoked_at: datetime | None = None,
) -> dict[str, Any]:
    return {
        "id": token_id,
        "member_id": MEMBER_ID,
        "expires_at": expires_at,
        "revoked_at": revoked_at,
    }
