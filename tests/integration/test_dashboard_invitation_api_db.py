"""TG-195 통합 테스트 — POST /dashboard/stores/{id}/invitations 연결키 발급.

로컬 Postgres(compose)가 떠 있을 때만 실행. 없으면 pytest.skip.

시나리오:
  I1  ONBOARDING 매장에 발급 → 200 + connection_key(8자)/expires_at, DB에 code_hash 저장
  I2  즉시 재발급 → 429 (owner 초대 쿨다운)
  I3  활성 owner 멤버십 존재 매장 → 발급 가능, 소비 시 owner 추가
"""

from __future__ import annotations

import hmac
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.common.error import AppException, AuthErrorCode
from app.common.error.error_handler import register_error_handlers
from app.common.dependencies import (
    get_create_store_invitation_usecase,
    get_dashboard_admin_session,
    get_revoke_store_invitation_usecase,
)
from app.core.adapters.inbound.dashboard_router import dashboard_router
from app.core.adapters.outbound.persistence.postgres_member_repository import PostgresMemberRepository
from app.core.application.member.create_store_invitation_usecase import (
    CreateStoreInvitationUsecase,
)
from app.core.application.member.revoke_store_invitation_usecase import (
    RevokeStoreInvitationUsecase,
)
from app.core.ports.external.dashboard_auth import DashboardAdminSession

DB_URL = "postgresql+psycopg://tempio:tempio@localhost:5432/tempio"
INVITE_SECRET = "integration-invite-secret"

_STORE_ID = uuid4()
_MEMBER_ID = uuid4()
_OWNER_STORE_ID = uuid4()
_OWNER_MEMBER_ID = uuid4()
_OWNER_MEMBERSHIP_ID = uuid4()
_CONSUMER_MEMBER_ID = uuid4()
_STAFF_MEMBER_ID = uuid4()
_ARCHIVED_STORE_ID = uuid4()


def _hash_key(key: str) -> str:
    return hmac.digest(
        INVITE_SECRET.encode(),
        key.strip().lower().encode(),
        "sha256",
    ).hex()


def _make_engine():
    engine = create_engine(DB_URL)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            exists = conn.execute(
                text(
                    """
                    SELECT EXISTS(
                        SELECT 1 FROM information_schema.tables
                        WHERE table_name = 'store_invitations'
                    )
                    """
                )
            ).scalar()
            if not exists:
                pytest.skip("store_invitations table not found — schema not applied")
    except Exception:
        pytest.skip("local postgres unavailable")
    return engine


def _seed_member(conn, member_id):
    conn.execute(
        text(
            """
            insert into members (id, name, oauth_provider, oauth_subject, status, created_at, updated_at)
            values (:id, :name, 'google', :subject, 'active', now(), now())
            """
        ),
        {"id": member_id, "name": "통합테스트 운영자", "subject": f"intg-{member_id}"},
    )


def _seed_store(conn, store_id, status):
    conn.execute(
        text(
            """
            insert into stores (id, name, address, region, store_type, status, created_at, updated_at)
            values (:id, :name, '서울 어딘가', '서울', 'CAFE', :status, now(), now())
            """
        ),
        {"id": store_id, "name": f"TG195 통합 {store_id}", "status": status},
    )


def _cleanup(engine):
    with engine.begin() as conn:
        for sid in (_STORE_ID, _OWNER_STORE_ID, _ARCHIVED_STORE_ID):
            conn.execute(text("delete from store_invitations where store_id = :s"), {"s": sid})
            conn.execute(text("delete from memberships where store_id = :s"), {"s": sid})
            conn.execute(text("delete from stores where id = :s"), {"s": sid})
        for mid in (_MEMBER_ID, _OWNER_MEMBER_ID, _CONSUMER_MEMBER_ID, _STAFF_MEMBER_ID):
            conn.execute(text("delete from members where id = :m"), {"m": mid})


def _build_client(member_id):
    repo = PostgresMemberRepository(
        sessionmaker(create_engine(DB_URL)), invite_code_hash_secret=INVITE_SECRET
    )
    usecase = CreateStoreInvitationUsecase(repo)
    revoke_usecase = RevokeStoreInvitationUsecase(repo)
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(dashboard_router, prefix="/api/v1")
    app.dependency_overrides[get_dashboard_admin_session] = lambda: DashboardAdminSession(
        member_id=str(member_id), email="ops@example.com"
    )
    app.dependency_overrides[get_create_store_invitation_usecase] = lambda: usecase
    app.dependency_overrides[get_revoke_store_invitation_usecase] = lambda: revoke_usecase
    return TestClient(app)


@pytest.fixture()
def engine():
    eng = _make_engine()
    _cleanup(eng)
    with eng.begin() as conn:
        _seed_member(conn, _MEMBER_ID)
        _seed_store(conn, _STORE_ID, "ONBOARDING")
        # I3용: owner 멤버십이 이미 있는 매장
        _seed_member(conn, _OWNER_MEMBER_ID)
        _seed_store(conn, _OWNER_STORE_ID, "ONBOARDING")
        # I8용: 연결 키를 발급하면 안 되는 상태의 매장
        _seed_store(conn, _ARCHIVED_STORE_ID, "ARCHIVED")
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values (:id, :m, :s, 'owner', 'active')
                """
            ),
            {"id": _OWNER_MEMBERSHIP_ID, "m": _OWNER_MEMBER_ID, "s": _OWNER_STORE_ID},
        )
    yield eng
    _cleanup(eng)
    eng.dispose()


def test_i1_issue_returns_connection_key_and_persists_hash(engine):
    client = _build_client(_MEMBER_ID)

    res = client.post(f"/api/v1/dashboard/stores/{_STORE_ID}/invitations")

    assert res.status_code == 200, res.text
    data = res.json()["data"]
    key = data["connection_key"]
    assert len(key) == 8
    assert data["invite_role"] == "owner"
    assert data["expires_at"]

    # DB에 평문이 아니라 해시가 저장됐고, 소비 로직과 같은 방식의 해시여야 한다.
    expected_hash = hmac.digest(
        INVITE_SECRET.encode(),
        key.strip().lower().encode(),
        "sha256",
    ).hex()
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "select code_hash, invite_role, used_at, revoked_at from store_invitations where store_id = :s"
                ),
                {"s": _STORE_ID},
            )
            .mappings()
            .first()
        )
    assert row is not None
    assert row["code_hash"] == expected_hash
    assert row["invite_role"] == "owner"
    assert row["used_at"] is None
    assert row["revoked_at"] is None


def test_i2_immediate_reissue_is_rate_limited(engine):
    client = _build_client(_MEMBER_ID)

    first = client.post(f"/api/v1/dashboard/stores/{_STORE_ID}/invitations")
    assert first.status_code == 200, first.text

    second = client.post(f"/api/v1/dashboard/stores/{_STORE_ID}/invitations")
    assert second.status_code == 429, second.text
    assert second.json()["code"] == "INVITATION_RATE_LIMITED"


def test_i3_existing_owner_can_issue_and_add_another_owner(engine):
    client = _build_client(_OWNER_MEMBER_ID)

    res = client.post(f"/api/v1/dashboard/stores/{_OWNER_STORE_ID}/invitations")

    assert res.status_code == 200, res.text
    key = res.json()["data"]["connection_key"]

    with engine.begin() as conn:
        _seed_member(conn, _CONSUMER_MEMBER_ID)

    repo = PostgresMemberRepository(
        sessionmaker(create_engine(DB_URL)), invite_code_hash_secret=INVITE_SECRET
    )
    context = repo.use_invitation_to_create_membership(_CONSUMER_MEMBER_ID, key)

    assert context.store.id == _OWNER_STORE_ID
    assert context.membership.member_id == _CONSUMER_MEMBER_ID
    assert context.membership.store_role == "owner"
    with engine.connect() as conn:
        roles = (
            conn.execute(
                text(
                    """
                select member_id, store_role, status
                from memberships
                where store_id = :store_id
                order by member_id::text
                """
                ),
                {"store_id": _OWNER_STORE_ID},
            )
            .mappings()
            .all()
        )

    assert {row["member_id"]: row["store_role"] for row in roles} == {
        _OWNER_MEMBER_ID: "owner",
        _CONSUMER_MEMBER_ID: "owner",
    }


def test_i4_reissue_revokes_previous_unused_owner_invite(engine):
    # 쿨다운(30s)을 지난 과거 미사용 초대를 심어, HTTP 재발급이 그것을 폐기하는지 본다.
    old_hash = _hash_key("OLDKEY0000000001")
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into store_invitations
                    (id, store_id, code_hash, invite_role, expires_at, created_at)
                values
                    (:id, :s, :h, 'owner', now() + interval '7 days', now() - interval '2 minutes')
                """
            ),
            {"id": uuid4(), "s": _STORE_ID, "h": old_hash},
        )

    res = _build_client(_MEMBER_ID).post(f"/api/v1/dashboard/stores/{_STORE_ID}/invitations")
    assert res.status_code == 200, res.text

    with engine.connect() as conn:
        rows = (
            conn.execute(
                text("select code_hash, revoked_at, used_at from store_invitations where store_id = :s"),
                {"s": _STORE_ID},
            )
            .mappings()
            .all()
        )

    old = [r for r in rows if r["code_hash"] == old_hash]
    fresh = [r for r in rows if r["revoked_at"] is None and r["used_at"] is None]
    assert len(old) == 1 and old[0]["revoked_at"] is not None  # 이전 키 폐기됨
    assert len(fresh) == 1 and fresh[0]["code_hash"] != old_hash  # 새 키만 유효


def test_i4b_delete_revokes_current_unused_owner_invite(engine):
    client = _build_client(_MEMBER_ID)
    issue_res = client.post(f"/api/v1/dashboard/stores/{_STORE_ID}/invitations")
    assert issue_res.status_code == 200, issue_res.text

    delete_res = client.delete(f"/api/v1/dashboard/stores/{_STORE_ID}/invitations")

    assert delete_res.status_code == 200, delete_res.text
    assert delete_res.json()["data"]["revoked_count"] == 1
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    """
                select revoked_at, used_at
                from store_invitations
                where store_id = :s
                """
                ),
                {"s": _STORE_ID},
            )
            .mappings()
            .first()
        )
    assert row["revoked_at"] is not None
    assert row["used_at"] is None


def test_i4bb_delete_revokes_existing_owner_invite_without_plaintext_key(engine):
    existing_hash = _hash_key("EXISTING")
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into store_invitations
                    (id, store_id, code_hash, invite_role, expires_at, created_at)
                values
                    (:id, :s, :h, 'owner', now() + interval '7 days', now() - interval '2 minutes')
                """
            ),
            {"id": uuid4(), "s": _STORE_ID, "h": existing_hash},
        )

    delete_res = _build_client(_MEMBER_ID).delete(f"/api/v1/dashboard/stores/{_STORE_ID}/invitations")

    assert delete_res.status_code == 200, delete_res.text
    assert delete_res.json()["data"]["revoked_count"] == 1
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    """
                select revoked_at, used_at
                from store_invitations
                where code_hash = :h
                """
                ),
                {"h": existing_hash},
            )
            .mappings()
            .first()
        )
    assert row["revoked_at"] is not None
    assert row["used_at"] is None


def test_i4c_delete_does_not_count_expired_unused_owner_invite(engine):
    expired_hash = _hash_key("EXPIRED1")
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into store_invitations
                    (id, store_id, code_hash, invite_role, expires_at, created_at)
                values
                    (:id, :s, :h, 'owner', now() - interval '1 minute', now() - interval '2 minutes')
                """
            ),
            {"id": uuid4(), "s": _STORE_ID, "h": expired_hash},
        )

    delete_res = _build_client(_MEMBER_ID).delete(f"/api/v1/dashboard/stores/{_STORE_ID}/invitations")

    assert delete_res.status_code == 200, delete_res.text
    assert delete_res.json()["data"]["revoked_count"] == 0
    with engine.connect() as conn:
        row = (
            conn.execute(
                text("select revoked_at from store_invitations where code_hash = :h"),
                {"h": expired_hash},
            )
            .mappings()
            .first()
        )
    assert row["revoked_at"] is None


def test_i4d_delete_invitation_is_idempotent(engine):
    client = _build_client(_MEMBER_ID)
    issue_res = client.post(f"/api/v1/dashboard/stores/{_STORE_ID}/invitations")
    assert issue_res.status_code == 200, issue_res.text

    first = client.delete(f"/api/v1/dashboard/stores/{_STORE_ID}/invitations")
    second = client.delete(f"/api/v1/dashboard/stores/{_STORE_ID}/invitations")

    assert first.status_code == 200, first.text
    assert first.json()["data"]["revoked_count"] == 1
    assert second.status_code == 200, second.text
    assert second.json()["data"]["revoked_count"] == 0
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    """
                select count(*) as row_count, count(revoked_at) as revoked_count
                from store_invitations
                where store_id = :s
                """
                ),
                {"s": _STORE_ID},
            )
            .mappings()
            .first()
        )
    assert row["row_count"] == 1
    assert row["revoked_count"] == 1


def test_i4e_deleted_invite_cannot_create_membership(engine):
    client = _build_client(_MEMBER_ID)
    issue_res = client.post(f"/api/v1/dashboard/stores/{_STORE_ID}/invitations")
    assert issue_res.status_code == 200, issue_res.text
    key = issue_res.json()["data"]["connection_key"]
    delete_res = client.delete(f"/api/v1/dashboard/stores/{_STORE_ID}/invitations")
    assert delete_res.status_code == 200, delete_res.text
    with engine.begin() as conn:
        _seed_member(conn, _CONSUMER_MEMBER_ID)

    repo = PostgresMemberRepository(
        sessionmaker(create_engine(DB_URL)), invite_code_hash_secret=INVITE_SECRET
    )
    with pytest.raises(AppException) as exc_info:
        repo.use_invitation_to_create_membership(_CONSUMER_MEMBER_ID, key)

    assert exc_info.value.error_code == AuthErrorCode.AUTH_INVITE_REVOKED
    with engine.connect() as conn:
        count = conn.execute(
            text("select count(*) from memberships where member_id = :m"),
            {"m": _CONSUMER_MEMBER_ID},
        ).scalar()
    assert count == 0


def test_i4f_delete_then_immediate_reissue_is_rate_limited(engine):
    client = _build_client(_MEMBER_ID)
    issue_res = client.post(f"/api/v1/dashboard/stores/{_STORE_ID}/invitations")
    assert issue_res.status_code == 200, issue_res.text
    delete_res = client.delete(f"/api/v1/dashboard/stores/{_STORE_ID}/invitations")
    assert delete_res.status_code == 200, delete_res.text

    reissue = client.post(f"/api/v1/dashboard/stores/{_STORE_ID}/invitations")

    assert reissue.status_code == 429, reissue.text
    assert reissue.json()["code"] == "INVITATION_RATE_LIMITED"


def test_i4g_delete_unknown_store_returns_404(engine):
    missing_store_id = uuid4()

    res = _build_client(_MEMBER_ID).delete(f"/api/v1/dashboard/stores/{missing_store_id}/invitations")

    assert res.status_code == 404, res.text
    assert res.json()["code"] == "STORE_NOT_FOUND"


def test_i5_onboarding_store_consumption_creates_membership(engine):
    # 소비 완화(ACTIVE→ACTIVE/ONBOARDING)를 실DB로: ONBOARDING 매장에서 사장 연결이 된다.
    repo = PostgresMemberRepository(
        sessionmaker(create_engine(DB_URL)), invite_code_hash_secret=INVITE_SECRET
    )
    issued = CreateStoreInvitationUsecase(repo).execute(_STORE_ID, None)

    with engine.begin() as conn:
        _seed_member(conn, _CONSUMER_MEMBER_ID)

    context = repo.use_invitation_to_create_membership(_CONSUMER_MEMBER_ID, issued.connection_key)

    assert context.store.id == _STORE_ID
    assert context.store.status == "ONBOARDING"
    assert context.membership.store_role == "owner"
    assert context.membership.status == "active"


def test_i7_staff_invite_on_onboarding_store_is_consumable(engine):
    # 제품 결정: 소비 완화(ACTIVE/ONBOARDING)는 staff/manager/viewer 초대에도 적용된다.
    staff_key = "STAFFKEY23456789"
    with engine.begin() as conn:
        _seed_member(conn, _STAFF_MEMBER_ID)
        conn.execute(
            text(
                """
                insert into store_invitations
                    (id, store_id, code_hash, invite_role, expires_at)
                values
                    (:id, :s, :h, 'staff', now() + interval '7 days')
                """
            ),
            {"id": uuid4(), "s": _STORE_ID, "h": _hash_key(staff_key)},
        )

    repo = PostgresMemberRepository(
        sessionmaker(create_engine(DB_URL)), invite_code_hash_secret=INVITE_SECRET
    )
    context = repo.use_invitation_to_create_membership(_STAFF_MEMBER_ID, staff_key)

    assert context.store.id == _STORE_ID
    assert context.store.status == "ONBOARDING"
    assert context.membership.store_role == "staff"
    assert context.membership.status == "active"


def test_i8_archived_store_issuance_returns_409_not_connectable(engine):
    # 소비 게이트에서 영원히 거부될 죽은 키를 발급하지 않는다.
    res = _build_client(_MEMBER_ID).post(f"/api/v1/dashboard/stores/{_ARCHIVED_STORE_ID}/invitations")

    assert res.status_code == 409, res.text
    assert res.json()["code"] == "STORE_NOT_CONNECTABLE"

    with engine.connect() as conn:
        count = conn.execute(
            text("select count(*) from store_invitations where store_id = :s"),
            {"s": _ARCHIVED_STORE_ID},
        ).scalar()
    assert count == 0


def test_i6_unknown_admin_member_is_nulled_not_500(engine):
    # 세션 member_id가 members에 없어도 FK 500이 아니라 attribution만 null로 낮춰 발급 성공.
    ghost_member = uuid4()
    res = _build_client(ghost_member).post(f"/api/v1/dashboard/stores/{_STORE_ID}/invitations")
    assert res.status_code == 200, res.text

    with engine.connect() as conn:
        row = (
            conn.execute(
                text("select created_by_member_id from store_invitations where store_id = :s"),
                {"s": _STORE_ID},
            )
            .mappings()
            .first()
        )
    assert row is not None
    assert row["created_by_member_id"] is None
