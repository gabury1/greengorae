from __future__ import annotations

import hmac
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.sql.elements import TextClause

from app.common.error import AppException, AuthErrorCode
from app.core.ports.auth_repository import (
    AuthMember,
    AuthMembershipContext,
    AuthRefreshToken,
)
from app.core.adapters.outbound.postgres_auth_repository import PostgresAuthRepository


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
        lowered = sql.lower()
        has_row = lowered.lstrip().startswith(("select", "insert", "with")) and (
            "returning" in lowered or lowered.lstrip().startswith(("select", "with"))
        )
        row = self.engine.rows.pop(0) if has_row and self.engine.rows else None
        rowcount = self.engine.rowcounts.pop(0) if lowered.lstrip().startswith("update") and self.engine.rowcounts else 1
        return FakeResult(row, rowcount=rowcount)

    def __enter__(self) -> FakeConnection:
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        return None


class FakeEngine:
    def __init__(self, rows: list[dict[str, Any] | None] | None = None, rowcounts: list[int] | None = None):
        self.rows = rows or []
        self.rowcounts = rowcounts or []
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.begin_count = 0
        self.connect_count = 0

    def begin(self) -> FakeConnection:
        self.begin_count += 1
        return FakeConnection(self)

    def connect(self) -> FakeConnection:
        self.connect_count += 1
        return FakeConnection(self)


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
        "app.core.adapters.outbound.postgres_auth_repository.create_engine",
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
    sql, params = engine.calls[0]
    assert "on conflict (oauth_provider, oauth_subject)" in sql.lower()
    assert params == {
        "id": params["id"],
        "oauth_provider": "kakao",
        "oauth_subject": "oauth-subject-1",
        "email": "member@example.com",
        "name": "Tempio Member",
    }
    assert engine.begin_count == 1


def test_find_active_membership_context_returns_store_status_for_usecase(monkeypatch):
    engine = FakeEngine([membership_context_row(store_status="ONBOARDING")])
    monkeypatch.setattr(
        "app.core.adapters.outbound.postgres_auth_repository.create_engine",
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
        "app.core.adapters.outbound.postgres_auth_repository.create_engine",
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
        "app.core.adapters.outbound.postgres_auth_repository.create_engine",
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
    assert "insert into settings_update_events" in sql
    assert "target_temperature_updated" in sql
    assert "'acked'" in sql
    assert any(call[1].get("feedback_type") == "PAUSE_AUTOMATION" for call in engine.calls)
    assert "from memberships mship" in sql
    assert len(engine.calls) == 16
    assert engine.begin_count == 1


def test_use_invitation_to_create_membership_hashes_normalized_code_and_uses_transaction(
    monkeypatch,
):
    engine = FakeEngine([membership_context_row(store_role="manager")])
    monkeypatch.setattr(
        "app.core.adapters.outbound.postgres_auth_repository.create_engine",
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
    assert "s.status = 'active'".lower() in sql
    assert "m.status = 'active'" in sql
    assert "m.withdrawn_at is null" in sql
    assert "insert into memberships" in sql
    assert "used_at = now()" in sql
    assert params["member_id"] == MEMBER_ID
    assert params["code_hash"] == expected_hash
    assert engine.begin_count == 1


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
        "app.core.adapters.outbound.postgres_auth_repository.create_engine",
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


def test_constructor_rejects_empty_invite_hash_secret(monkeypatch):
    monkeypatch.setattr(
        "app.core.adapters.outbound.postgres_auth_repository.create_engine",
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
        "app.core.adapters.outbound.postgres_auth_repository.create_engine",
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
            "app.core.adapters.outbound.postgres_auth_repository.create_engine",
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
        "app.core.adapters.outbound.postgres_auth_repository.create_engine",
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
        "app.core.adapters.outbound.postgres_auth_repository.create_engine",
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
