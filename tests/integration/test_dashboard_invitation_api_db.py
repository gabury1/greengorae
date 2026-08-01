"""TG-195 통합 테스트 — POST /dashboard/stores/{id}/invitations 연결키 발급.

로컬 Postgres(compose)가 떠 있고 `store_invitations` 테이블이 있을 때만 실행 — 아니면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.

시나리오:
  I1  ONBOARDING 매장에 발급 → 200 + connection_key(8자)/expires_at, DB에 code_hash 저장
  I2  즉시 재발급 → 429 (owner 초대 쿨다운)
  I3  활성 owner 멤버십 존재 매장 → 발급 가능, 소비 시 owner 추가
"""

from __future__ import annotations

import hmac
from datetime import datetime, timezone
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
from app.core.adapters.outbound.persistence.postgres_member_repository import (
    PostgresMemberRepository,
)
from app.core.adapters.outbound.persistence.postgres_membership_repository import (
    PostgresMembershipRepository,
)
from app.core.adapters.outbound.persistence.postgres_store_invitation_repository import (
    PostgresStoreInvitationRepository,
)
from app.core.adapters.outbound.persistence.postgres_store_queries import PostgresStoreQueries
from app.core.adapters.outbound.persistence.postgres_store_repository import PostgresStoreRepository
from app.core.adapters.outbound.persistence.sqlalchemy_unit_of_work import SqlAlchemyUnitOfWork
from app.core.application.auth.redeem_store_invitation_usecase import (
    RedeemStoreInvitationUsecase,
)
from app.core.application.membership.create_store_invitation_usecase import (
    CreateStoreInvitationUsecase,
)
from app.core.application.membership.revoke_store_invitation_usecase import (
    RevokeStoreInvitationUsecase,
)
from app.core.ports.external.dashboard_auth import DashboardSession

from tests.integration.conftest import make_integration_engine


from tests.integration.conftest import DB_URL

INVITE_SECRET = "integration-invite-secret"

_STORE_ID = uuid4()
_MEMBER_ID = uuid4()
_OWNER_STORE_ID = uuid4()
_OWNER_MEMBER_ID = uuid4()
_OWNER_MEMBERSHIP_ID = uuid4()
_CONSUMER_MEMBER_ID = uuid4()
_STAFF_MEMBER_ID = uuid4()
_ARCHIVED_STORE_ID = uuid4()
_SUSPENDED_MEMBER_ID = uuid4()
_REJOIN_MEMBER_ID = uuid4()


def _hash_key(key: str) -> str:
    return hmac.digest(
        INVITE_SECRET.encode(),
        key.strip().lower().encode(),
        "sha256",
    ).hex()


def _make_engine():
    return make_integration_engine(DB_URL, required_tables={"store_invitations": "schema not applied"})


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
        for mid in (
            _MEMBER_ID,
            _OWNER_MEMBER_ID,
            _CONSUMER_MEMBER_ID,
            _STAFF_MEMBER_ID,
            _SUSPENDED_MEMBER_ID,
            _REJOIN_MEMBER_ID,
        ):
            conn.execute(text("delete from memberships where member_id = :m"), {"m": mid})
            conn.execute(text("delete from members where id = :m"), {"m": mid})


def _wiring():
    """실 DB 배선 한 벌 — 저장소들과 그것을 묶는 `UnitOfWork` 가 **같은 sessionmaker** 를 쓴다.

    같은 팩토리여야 `write_tx` 가 주변 트랜잭션에 합류한다(persistence/write_tx.py). 여기서
    저장소마다 다른 sessionmaker 를 세우면 합류가 조용히 깨져 "폐기와 발급이 한 트랜잭션"이
    아니게 되고, 그래도 대부분의 단언은 통과한다 — 그래서 배선을 한 함수에 모은다.
    """
    session_factory = sessionmaker(create_engine(DB_URL))
    return (
        PostgresStoreInvitationRepository(session_factory),
        PostgresStoreRepository(session_factory),
        PostgresStoreQueries(session_factory),
        PostgresMemberRepository(session_factory),
        PostgresMembershipRepository(session_factory),
        SqlAlchemyUnitOfWork(session_factory),
    )


def _make_redeem() -> RedeemStoreInvitationUsecase:
    """연결 키 **소비** 트랜잭션. 구 `PostgresStoreInvitationRepository.redeem` 의 자리다.

    조인 토큰·토큰 서비스는 `JoinStoreUsecase` 의 일이고 여기서는 안 쓴다 — 그래서 소비만
    직접 태울 수 있다(그 분리가 이 usecase 를 따로 둔 이유이기도 하다).
    """
    invitation_repo, store_repo, _queries, member_repo, membership_repo, uow = _wiring()
    return RedeemStoreInvitationUsecase(
        invitation_repo,
        store_repo,
        member_repo,
        membership_repo,
        uow,
        invite_code_hash_secret=INVITE_SECRET,
    )


def _build_client(member_id):
    invitation_repo, store_repo, queries, _member_repo, _membership_repo, uow = _wiring()
    usecase = CreateStoreInvitationUsecase(
        invitation_repo,
        store_repo,
        uow,
        invite_code_hash_secret=INVITE_SECRET,
    )
    revoke_usecase = RevokeStoreInvitationUsecase(invitation_repo, queries, uow)
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(dashboard_router, prefix="/api/v1")
    app.dependency_overrides[get_dashboard_admin_session] = lambda: DashboardSession(
        member_id=str(member_id),
        email="ops@example.com",
        is_platform_admin=True,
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

    context = _make_redeem().execute(code=key, member_id=_CONSUMER_MEMBER_ID, now=datetime.now(timezone.utc))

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

    with pytest.raises(AppException) as exc_info:
        _make_redeem().execute(code=key, member_id=_CONSUMER_MEMBER_ID, now=datetime.now(timezone.utc))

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
    invitation_repo, store_repo, _queries, _member_repo, _membership_repo, uow = _wiring()
    issued = CreateStoreInvitationUsecase(
        invitation_repo,
        store_repo,
        uow,
        invite_code_hash_secret=INVITE_SECRET,
    ).execute(_STORE_ID, None)

    with engine.begin() as conn:
        _seed_member(conn, _CONSUMER_MEMBER_ID)

    context = _make_redeem().execute(
        code=issued.connection_key, member_id=_CONSUMER_MEMBER_ID, now=datetime.now(timezone.utc)
    )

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

    context = _make_redeem().execute(
        code=staff_key, member_id=_STAFF_MEMBER_ID, now=datetime.now(timezone.utc)
    )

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


# ── I-8: use_invitation 실패 사유별 실 DB 케이스 ────────────────────────────────
# 정상 소비가 아닌 초대는 메인 SELECT가 None을 돌려 _raise_invitation_error로 넘어가고,
# 거기서 사유별 분기가 갈린다. 아래는 그 분기들(ALREADY_USED·EXPIRED·STORE_NOT_ACTIVE·
# MEMBER_NOT_ALLOWED·ALREADY_HAS_STORE)이 실 Postgres에서 실제로 켜지는지 확인한다.


def test_i9_used_invitation_maps_to_already_used(engine):
    key = "USEDKEY012345678"
    with engine.begin() as conn:
        _seed_member(conn, _CONSUMER_MEMBER_ID)
        conn.execute(
            text(
                """
                insert into store_invitations
                    (id, store_id, code_hash, invite_role, expires_at, used_at)
                values
                    (:id, :s, :h, 'owner', now() + interval '7 days', now())
                """
            ),
            {"id": uuid4(), "s": _STORE_ID, "h": _hash_key(key)},
        )

    with pytest.raises(AppException) as exc_info:
        _make_redeem().execute(code=key, member_id=_CONSUMER_MEMBER_ID, now=datetime.now(timezone.utc))

    assert exc_info.value.error_code == AuthErrorCode.AUTH_INVITE_ALREADY_USED


def test_i10_expired_invitation_maps_to_expired(engine):
    key = "EXPRKEY012345678"
    with engine.begin() as conn:
        _seed_member(conn, _CONSUMER_MEMBER_ID)
        conn.execute(
            text(
                """
                insert into store_invitations
                    (id, store_id, code_hash, invite_role, expires_at)
                values
                    (:id, :s, :h, 'owner', now() - interval '1 minute')
                """
            ),
            {"id": uuid4(), "s": _STORE_ID, "h": _hash_key(key)},
        )

    with pytest.raises(AppException) as exc_info:
        _make_redeem().execute(code=key, member_id=_CONSUMER_MEMBER_ID, now=datetime.now(timezone.utc))

    assert exc_info.value.error_code == AuthErrorCode.AUTH_INVITE_EXPIRED


def test_i11_invitation_on_archived_store_maps_to_store_not_active(engine):
    # 초대 자체는 신선하지만 매장이 ARCHIVED — 소비 게이트(ACTIVE/ONBOARDING)에서 거부.
    key = "ARCHKEY012345678"
    with engine.begin() as conn:
        _seed_member(conn, _CONSUMER_MEMBER_ID)
        conn.execute(
            text(
                """
                insert into store_invitations
                    (id, store_id, code_hash, invite_role, expires_at)
                values
                    (:id, :s, :h, 'owner', now() + interval '7 days')
                """
            ),
            {"id": uuid4(), "s": _ARCHIVED_STORE_ID, "h": _hash_key(key)},
        )

    with pytest.raises(AppException) as exc_info:
        _make_redeem().execute(code=key, member_id=_CONSUMER_MEMBER_ID, now=datetime.now(timezone.utc))

    assert exc_info.value.error_code == AuthErrorCode.AUTH_STORE_NOT_ACTIVE


def test_i12_suspended_member_maps_to_member_not_allowed(engine):
    key = "SUSPKEY012345678"
    with engine.begin() as conn:
        _seed_member(conn, _SUSPENDED_MEMBER_ID)
        conn.execute(
            text("update members set status = 'suspended' where id = :m"),
            {"m": _SUSPENDED_MEMBER_ID},
        )
        conn.execute(
            text(
                """
                insert into store_invitations
                    (id, store_id, code_hash, invite_role, expires_at)
                values
                    (:id, :s, :h, 'owner', now() + interval '7 days')
                """
            ),
            {"id": uuid4(), "s": _STORE_ID, "h": _hash_key(key)},
        )

    with pytest.raises(AppException) as exc_info:
        _make_redeem().execute(code=key, member_id=_SUSPENDED_MEMBER_ID, now=datetime.now(timezone.utc))

    assert exc_info.value.error_code == AuthErrorCode.AUTH_MEMBER_NOT_ALLOWED


def test_i13_member_with_active_store_can_join_another_store(engine):
    # 이미 다른 매장에 active 멤버십이 있는 member 가 또 다른 매장 초대를 소비한다 —
    # 20260728_0001 이후 이건 **정상 동작**이다(다점포 점주·겸직). 예전엔 메인 SELECT의
    # ~exists 게이트가 막았다. _OWNER_MEMBER_ID는 fixture가 _OWNER_STORE_ID에 active owner
    # 멤버십을 심어 둔 계정이라, 성공하면 이 회원은 두 매장에 동시에 active 가 된다.
    key = "HASSTORE23456789"
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into store_invitations
                    (id, store_id, code_hash, invite_role, expires_at)
                values
                    (:id, :s, :h, 'owner', now() + interval '7 days')
                """
            ),
            {"id": uuid4(), "s": _STORE_ID, "h": _hash_key(key)},
        )

    context = _make_redeem().execute(code=key, member_id=_OWNER_MEMBER_ID, now=datetime.now(timezone.utc))

    assert context.membership.store_id == _STORE_ID
    assert context.membership.status == "active"
    # 기존 매장 소속이 밀려나지 않고 둘 다 active 로 남는지까지 확인한다.
    with engine.begin() as conn:
        active_store_ids = {
            str(row[0])
            for row in conn.execute(
                text("select store_id from memberships where member_id = :m and status = 'active'"),
                {"m": _OWNER_MEMBER_ID},
            )
        }
    assert active_store_ids == {str(_OWNER_STORE_ID), str(_STORE_ID)}


# ── I-7: 같은 매장 재합류 — 보관된 소속을 **되살린다** ────────────────────────
#
# ⚠️ **2026-08-02 에 이 자리의 계약이 바뀌었다.** 전에는 원자 `redeem` 이 `memberships` 로
# 새 행을 **무조건 INSERT** 했고, 같은 매장에 보관(archived)된 소속이 이미 있으면
# `uq_memberships_member_id_store_id` 를 위반해 `AUTH_MEMBER_ALREADY_HAS_STORE`(409)가 나갔다.
# 즉 **한 번 나간 매장에는 초대로 다시 못 들어왔다.**
#
# 소비 조율이 usecase 로 올라오면서 소속 부여는 대시보드 부여와 **같은 조립**
# (`app/core/application/membership/membership_grants.py`)이 진다. 그 조립이 "보관된 행이
# 있으면 되살리고 없으면 만든다" 는 재활성 분기를 들고 있어, 같은 요청이 이제
# **200 + active 소속**이 된다. 소속을 만드는 규칙이 경로마다 갈리지 않는다는 것이 이
# 전환의 이득이고, 그 대가가 이 응답 변화다. 되돌리려면 여기가 아니라 그 모듈의
# `grant_in_transaction` 이 타는 재활성 분기(`_reach` → `MembershipRepository.update`)를
# 봐야 한다 — 저장소 원자 `MembershipRepository.grant` 는 같은 판에 걷혔고 지금 없다.
#
# 남은 `AUTH_MEMBER_ALREADY_HAS_STORE` 는 이제 소비 경로에서 안 난다 — 그 코드를 내던
# `_is_membership_uniqueness_integrity_error` 는 어댑터와 함께 걷혔다. 같은 유니크 위반은
# 이제 정본 C 의 `except IntegrityError` 가 `DASHBOARD_MEMBERSHIP_CONFLICT` 로 옮긴다.
# 그 코드를 카탈로그에 남겨 둔 이유는 `app/common/error/errorcode/auth_error_code.py` 에 적었다.


def test_i14_rejoin_same_store_reactivates_the_archived_membership(engine):
    key = "REJOIN0123456789"
    with engine.begin() as conn:
        _seed_member(conn, _REJOIN_MEMBER_ID)
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values (:id, :m, :s, 'staff', 'archived')
                """
            ),
            {"id": uuid4(), "m": _REJOIN_MEMBER_ID, "s": _STORE_ID},
        )
        conn.execute(
            text(
                """
                insert into store_invitations
                    (id, store_id, code_hash, invite_role, expires_at)
                values
                    (:id, :s, :h, 'staff', now() + interval '7 days')
                """
            ),
            {"id": uuid4(), "s": _STORE_ID, "h": _hash_key(key)},
        )

    context = _make_redeem().execute(code=key, member_id=_REJOIN_MEMBER_ID, now=datetime.now(timezone.utc))

    assert context.membership.status == "active"
    assert context.membership.store_role == "staff"
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text("select id, status from memberships where member_id = :m"),
                {"m": _REJOIN_MEMBER_ID},
            )
            .mappings()
            .all()
        )
        used_at = conn.execute(
            text("select used_at from store_invitations where code_hash = :h"),
            {"h": _hash_key(key)},
        ).scalar()
    # 새 행을 만들지 않고 **그 행을** 되살린다 — 같은 매장 중복 행이 쌓이지 않는다.
    assert len(rows) == 1
    assert rows[0]["status"] == "active"
    assert rows[0]["id"] == context.membership.id
    # 소진 표시와 소속 부여가 같은 트랜잭션이다.
    assert used_at is not None
