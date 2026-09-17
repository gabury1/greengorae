"""TG-195 통합 테스트 — POST /dashboard/stores/{id}/invitations 연결키 발급.

로컬 Postgres(compose)가 떠 있고 `store_invitations` 테이블이 있을 때만 실행 — 아니면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.

시나리오:
  I1  ONBOARDING 매장에 발급 → 200 + connection_key(8자)/expires_at, DB에 code_hash 저장
  I2  즉시 재발급 → 429 (owner 초대 쿨다운)
  I3  활성 owner 멤버십 존재 매장 → 발급 가능, 소비 시 owner 추가

NOTE **이 파일에서 트랜잭션 경계를 재는 것은 둘뿐이다**(2026-08-02, 검수 #12): `I2b`(발급이
실패했을 때 선행 폐기가 안 남는가) · `I20`(부여가 실패했을 때 소진 표시가 안 남는가).
나머지는 전부 성공 경로라 경계가 있든 없든 결과가 같다 — 원자성은 실패 경로에서만 보인다.

**대역으로는 못 재는 축이다.** fake 저장소는 dict 를 즉시 바꿔 되돌릴 트랜잭션이 없고,
`tests/unit/test_unit_of_work.py` 는 `write_tx`/`UnitOfWork` 를 손으로 배선해 **헬퍼 자체**만
잰다("이 usecase 가 그 헬퍼를 옳게 쓰나"는 안 잰다). 대역이 잡는 것은 usecase 가 블록을
아예 안 여는 갈래 하나뿐이고(`tests/unit/test_create_store_invitation_usecase.py` ·
`.../test_join_store_usecase.py` 의 `uow.entered`), 합류·롤백이 실제로 사는지는
커밋 경계가 실재하는 여기서만 관측된다.

NOTE 동시성 회귀 그물(`I15`~`I19`)은 그 아래 별도 구획에 있다 — 원자를 `UnitOfWork` 로
가르며 잃은 락·경계 보장을 재는 자리다.
"""

from __future__ import annotations

import hmac
import threading
import time
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

from app.common.error import AppException, AuthErrorCode, MembershipErrorCode
from app.common.error.error_handler import register_error_handlers
from app.common.dependencies import (
    get_create_store_invitation_usecase,
    get_dashboard_admin_session,
    get_revoke_store_invitation_usecase,
)
from app.core.adapters.inbound.dashboard_router import dashboard_router
from app.core.adapters.outbound.persistence.repositories.postgres_member_repository import (
    PostgresMemberRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_membership_repository import (
    PostgresMembershipRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_store_invitation_repository import (
    PostgresStoreInvitationRepository,
)
from app.core.adapters.outbound.persistence.queries.postgres_store_queries import PostgresStoreQueries
from app.core.adapters.outbound.persistence.repositories.postgres_store_repository import (
    PostgresStoreRepository,
)
from app.core.adapters.outbound.persistence.sqlalchemy_unit_of_work import SqlAlchemyUnitOfWork
from app.core.domain.services.membership.membership_grant_service import MembershipGrantService
from app.core.domain.services.membership.store_invitation_issue_service import (
    StoreInvitationIssueService,
)
from app.core.application.membership.join_store_usecase import JoinStoreUsecase
from app.core.ports.contracts.session import SessionTokens
from app.core.application.membership.create_store_invitation_usecase import (
    CreateStoreInvitationUsecase,
)
from app.core.application.membership.revoke_store_invitation_usecase import (
    RevokeStoreInvitationUsecase,
)
from app.core.ports.external.dashboard_auth import DashboardSession
from app.core.domain.services.membership.membership_rules_service import MembershipRulesService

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
        PostgresMemberRepository(session_factory, MembershipRulesService()),
        PostgresMembershipRepository(session_factory, MembershipRulesService()),
        SqlAlchemyUnitOfWork(session_factory),
    )


class _FixedClaims:
    """가입 토큰 대역 — 위조·만료 판정은 어댑터 뒤 일이라 이 그물이 재는 것이 아니다."""

    def __init__(self, member_id):
        self.member_id = member_id

    def verify_join_store_token(self, token):
        return self


class _StubSessionTokens:
    """세션 발급 대역 — 이 파일이 재는 것은 실 DB 위의 **소비 트랜잭션**이다."""

    def issue_session(self, context, *, now):
        return SessionTokens(access_token="access", refresh_token="refresh")


def _make_redeem(member_id=None) -> JoinStoreUsecase:
    """연결 키 소비 + 세션 발급. 소비 트랜잭션이 실 DB 위에서 도는지가 이 그물의 대상이다."""
    invitation_repo, store_repo, _queries, member_repo, membership_repo, uow = _wiring()
    return JoinStoreUsecase(
        invitation_repo,
        store_repo,
        member_repo,
        MembershipGrantService(membership_repo),
        uow,
        _FixedClaims(member_id if member_id is not None else _CONSUMER_MEMBER_ID),
        _StubSessionTokens(),
        invite_code_hash_secret=INVITE_SECRET,
    )


def _build_client(member_id):
    invitation_repo, store_repo, queries, _member_repo, _membership_repo, uow = _wiring()
    usecase = CreateStoreInvitationUsecase(
        StoreInvitationIssueService(invitation_repo),
        store_repo,
        uow,
        invite_code_hash_secret=INVITE_SECRET,
    )
    revoke_usecase = RevokeStoreInvitationUsecase(invitation_repo, queries)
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
    assert second.json()["code"] == "INVITE_RATE_LIMITED"


def test_i2b_rate_limited_reissue_leaves_the_previous_key_alive(engine):
    """**429 + 아무것도 안 바뀜.** 발급 usecase 가 docstring 으로 못박은 계약이다.

    재발급은 `find_all`(열린 것) → `update(revoke)` → `create` 순서고, 429 는 마지막
    `create` **안**(어댑터의 DB 시계 쿨다운 술어)에서 난다. 그 시점엔 선행 폐기 UPDATE 가
    이미 발행돼 있다 — 트랜잭션 경계가 실재해야만 그것이 되돌아간다.

    경계가 없으면 사용자는 **429 를 받고 가지고 있던 연결 키가 폐기된다.** 응답만 보면
    아무 일도 안 일어난 것처럼 보이므로 위 `test_i2` 는 그 상태에서도 초록이다.

    **뮤테이션 실측(2026-08-02):** 셋 다 여기서 빨개진다 —
      ① `write_tx` 의 합류 분기 제거(늘 새 세션) → 폐기가 자기 세션에서 즉시 커밋
      ② `SqlAlchemyUnitOfWork.__exit__` 의 롤백 → 커밋 → 폐기가 커밋
      ③ usecase 의 `with self._unit_of_work:` 벗기기 → ①과 같은 모양
    ①·②는 초대·작업서·소속 그물 어디에서도 안 잡히던 것들이다(③만 단위 그물이 잡았다).
    """
    client = _build_client(_MEMBER_ID)
    first = client.post(f"/api/v1/dashboard/stores/{_STORE_ID}/invitations")
    assert first.status_code == 200, first.text
    key = first.json()["data"]["connection_key"]

    second = client.post(f"/api/v1/dashboard/stores/{_STORE_ID}/invitations")
    assert second.status_code == 429, second.text

    # (1) 저장 상태 — 행이 하나 그대로고, 폐기 표시가 안 붙었다.
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text("select code_hash, revoked_at, used_at from store_invitations where store_id = :s"),
                {"s": _STORE_ID},
            )
            .mappings()
            .all()
        )
    assert len(rows) == 1, "429 인데 새 행이 남았다 — INSERT 가 롤백되지 않았다"
    assert rows[0]["code_hash"] == _hash_key(key)
    assert rows[0]["revoked_at"] is None, "429 인데 선행 폐기가 커밋됐다 — 사용자의 연결 키가 죽었다"
    assert rows[0]["used_at"] is None

    # (2) 사용자가 보는 것 — 그 키로 아직 합류할 수 있다. 저장 상태보다 이쪽이 계약이다.
    with engine.begin() as conn:
        _seed_member(conn, _CONSUMER_MEMBER_ID)
    redeemed = _make_redeem(_CONSUMER_MEMBER_ID).execute(join_store_token="t", invite_code=key)
    assert redeemed.store_id == _STORE_ID


def test_i3_existing_owner_can_issue_and_add_another_owner(engine):
    client = _build_client(_OWNER_MEMBER_ID)

    res = client.post(f"/api/v1/dashboard/stores/{_OWNER_STORE_ID}/invitations")

    assert res.status_code == 200, res.text
    key = res.json()["data"]["connection_key"]

    with engine.begin() as conn:
        _seed_member(conn, _CONSUMER_MEMBER_ID)

    redeemed = _make_redeem(_CONSUMER_MEMBER_ID).execute(join_store_token="t", invite_code=key)

    assert redeemed.store_id == _OWNER_STORE_ID
    assert redeemed.member_id == _CONSUMER_MEMBER_ID
    assert redeemed.store_role == "owner"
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
        _make_redeem(_CONSUMER_MEMBER_ID).execute(join_store_token="t", invite_code=key)

    assert exc_info.value.error_code == MembershipErrorCode.INVITE_REVOKED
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
    assert reissue.json()["code"] == "INVITE_RATE_LIMITED"


def test_i4g_delete_unknown_store_returns_404(engine):
    missing_store_id = uuid4()

    res = _build_client(_MEMBER_ID).delete(f"/api/v1/dashboard/stores/{missing_store_id}/invitations")

    assert res.status_code == 404, res.text
    assert res.json()["code"] == "STORE_NOT_FOUND"


def test_i5_onboarding_store_consumption_creates_membership(engine):
    # 소비 완화(ACTIVE→ACTIVE/ONBOARDING)를 실DB로: ONBOARDING 매장에서 사장 연결이 된다.
    invitation_repo, store_repo, _queries, _member_repo, _membership_repo, uow = _wiring()
    issued = CreateStoreInvitationUsecase(
        StoreInvitationIssueService(invitation_repo),
        store_repo,
        uow,
        invite_code_hash_secret=INVITE_SECRET,
    ).execute(store_id=_STORE_ID, created_by_member_id=None)

    with engine.begin() as conn:
        _seed_member(conn, _CONSUMER_MEMBER_ID)

    redeemed = _make_redeem(_CONSUMER_MEMBER_ID).execute(
        join_store_token="t", invite_code=issued.connection_key
    )

    assert redeemed.store_id == _STORE_ID
    assert redeemed.store_role == "owner"
    assert redeemed.membership_status == "active"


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

    redeemed = _make_redeem(_STAFF_MEMBER_ID).execute(join_store_token="t", invite_code=staff_key)

    assert redeemed.store_id == _STORE_ID
    assert redeemed.store_role == "staff"
    assert redeemed.membership_status == "active"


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
        _make_redeem(_CONSUMER_MEMBER_ID).execute(join_store_token="t", invite_code=key)

    assert exc_info.value.error_code == MembershipErrorCode.INVITE_ALREADY_USED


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
        _make_redeem(_CONSUMER_MEMBER_ID).execute(join_store_token="t", invite_code=key)

    assert exc_info.value.error_code == MembershipErrorCode.INVITE_EXPIRED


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
        _make_redeem(_CONSUMER_MEMBER_ID).execute(join_store_token="t", invite_code=key)

    assert exc_info.value.error_code == AuthErrorCode.STORE_NOT_ACTIVE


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
        _make_redeem(_SUSPENDED_MEMBER_ID).execute(join_store_token="t", invite_code=key)

    assert exc_info.value.error_code == AuthErrorCode.MEMBER_NOT_ALLOWED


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

    redeemed = _make_redeem(_OWNER_MEMBER_ID).execute(join_store_token="t", invite_code=key)

    assert redeemed.store_id == _STORE_ID
    assert redeemed.membership_status == "active"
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
# NOTE **2026-08-02 에 이 자리의 계약이 바뀌었다.** 전에는 원자 `redeem` 이 `memberships` 로
# 새 행을 **무조건 INSERT** 했고, 같은 매장에 보관(archived)된 소속이 이미 있으면
# `uq_memberships_member_id_store_id` 를 위반해 `AUTH_MEMBER_ALREADY_HAS_STORE`(409)가 나갔다.
# 즉 **한 번 나간 매장에는 초대로 다시 못 들어왔다.**
#
# 소비 조율이 저장소 밖으로 올라오면서 소속 부여는 대시보드 부여와 **같은 조립**
# (`app/core/domain/services/membership/membership_grant_service.py`)이 진다. 그 조립이
# "보관된 행이 있으면 되살리고 없으면 만든다" 는 재활성 분기를 들고 있어, 같은 요청이 이제
# **200 + active 소속**이 된다. 소속을 만드는 규칙이 경로마다 갈리지 않는다는 것이 이
# 전환의 이득이고, 그 대가가 이 응답 변화다. 되돌리려면 여기가 아니라 그 서비스의
# `grant` 가 타는 재활성 분기(`_reach` → `MembershipRepository.update`)를
# 봐야 한다 — 저장소 원자 `MembershipRepository.grant` 는 같은 판에 걷혔고 지금 없다.
#
# 그 코드는 2026-08-06 에 카탈로그에서도 걷혔다 — 그것을 내던
# `_is_membership_uniqueness_integrity_error` 가 어댑터와 함께 사라져 던지는 자리가 0이었기
# 때문이다. 같은 유니크 위반은 이제 정본 C 의 `except IntegrityError` 가
# `MembershipErrorCode.MEMBERSHIP_CONFLICT` 로 옮긴다. 걷은 사정은
# `app/common/error/errorcode/auth_error_code.py` 의 `AUTH_REFRESH_TOKEN_REVOKED` 위 NOTE 에 있다.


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

    redeemed = _make_redeem(_REJOIN_MEMBER_ID).execute(join_store_token="t", invite_code=key)

    assert redeemed.membership_status == "active"
    assert redeemed.store_role == "staff"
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
    # 행이 **하나**라는 것이 주장의 본체다 — 새 행을 만들었으면 둘이 된다.
    assert len(rows) == 1
    assert rows[0]["status"] == "active"
    # 소진 표시와 소속 부여가 같은 트랜잭션이다.
    assert used_at is not None


# ---------------------------------------------------------------------------
# 동시성 회귀 — 원자가 UnitOfWork 로 갈리면서 한 문장/한 락이 주던 보장을 잃은 자리들
# ---------------------------------------------------------------------------


def _blocked_backends(eng) -> int:
    """이 데이터베이스에서 락을 기다리는 백엔드 수.

    `time.sleep` 대신 이걸 쓴다 — "상대가 정말 막혔나"를 재지 않고 자면 느린 기계에서
    순서가 뒤바뀌어 **아무것도 안 재는 초록**이 된다(아래 발급 경합은 순서가 바뀌면
    고치기 전에도 429 가 나온다). `datname` 으로 좁히는 이유는 갈래마다 테스트 DB 를
    가르기 때문이다 — 형제 워크트리의 대기가 섞이면 안 된다.
    """
    with eng.connect() as conn:
        return conn.execute(
            text(
                """
                select count(*) from pg_locks l
                join pg_stat_activity a on a.pid = l.pid
                where not l.granted and a.datname = current_database()
                """
            )
        ).scalar_one()


def test_i15_concurrent_issue_on_the_same_store_is_rate_limited_not_500(engine):
    """같은 매장 동시 발급 — 부분 UNIQUE 위반이 500 이 아니라 **429** 로 나가야 한다.

    구 원자 `issue` 는 메서드 첫 문장이 `select stores.status … FOR UPDATE` 였고, 그 매장
    행 뮤텍스가 쿨다운 검사 → 선행 폐기 → INSERT 전체를 매장 단위로 직렬화했다. 그래서
    뒤엣것은 락에서 기다렸다가 30초 쿨다운에 걸려 **429** 를 받았지 유니크 위반에 닿을 수
    없었다. 조율이 usecase 로 올라가면서 그 락이 `StoreRepository.find`(잠그지 않는 R 슬롯)
    가 됐고, 둘이 나란히 쿨다운을 통과해 뒤엣것이
    `uq_store_invitations_open_per_store_role` 에서 죽는 경로가 열렸다 — `IntegrityError`
    는 앱 어디서도 번역되지 않아 포괄 핸들러가 **500** 으로 낸다.

    재현: 다른 커넥션이 열린 owner 초대를 INSERT 하고 **커밋하지 않은 채** 쥔다.
      · 쿨다운 SELECT 는 그 행을 못 본다(READ COMMITTED) → 통과
      · 이어지는 INSERT 는 유니크 인덱스에서 그 트랜잭션을 기다린다
      · 홀더가 커밋하는 순간 UniqueViolation
    이것이 두 요청이 나란히 달렸을 때의 상태다. 홀더가 **정말 막았는지**를
    `_blocked_backends` 로 확인한 뒤에 커밋한다 — 안 그러면 쿨다운이 먼저 걸려 이 그물이
    다른 것을 재게 된다.
    """
    holding = threading.Event()
    release = threading.Event()
    failures: list[BaseException] = []
    result: dict[str, object] = {}

    def _hold_an_open_invitation():
        try:
            with engine.connect() as conn:
                with conn.begin():
                    conn.execute(
                        text(
                            """
                            insert into store_invitations
                                (id, store_id, code_hash, invite_role, expires_at, created_at)
                            values
                                (:id, :s, :h, 'owner', now() + interval '7 days', now())
                            """
                        ),
                        {"id": uuid4(), "s": _STORE_ID, "h": _hash_key("RACEHOLD")},
                    )
                    holding.set()
                    assert release.wait(timeout=20), "상대가 유니크 인덱스에서 안 막혔다"
        except BaseException as exc:  # noqa: BLE001 — 스레드에서 삼키면 초록으로 위장된다
            failures.append(exc)
            holding.set()

    def _issue():
        try:
            assert holding.wait(timeout=20), "홀더가 행을 못 잡았다"
            res = _build_client(_MEMBER_ID).post(f"/api/v1/dashboard/stores/{_STORE_ID}/invitations")
            result["status"] = res.status_code
            result["body"] = res.json()
        except BaseException as exc:  # noqa: BLE001
            failures.append(exc)

    threads = [threading.Thread(target=_hold_an_open_invitation), threading.Thread(target=_issue)]
    for thread in threads:
        thread.start()

    assert holding.wait(timeout=20), "홀더가 행을 못 잡았다"
    deadline = time.monotonic() + 20
    while _blocked_backends(engine) == 0 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert _blocked_backends(engine) > 0, "발급이 유니크 인덱스에서 안 막혔다 — 창이 안 열렸다"
    release.set()

    for thread in threads:
        thread.join(timeout=30)
        assert not thread.is_alive(), "스레드가 안 끝났다"

    assert failures == [], f"경합이 번역 없는 예외로 샜다(프로덕션에서는 포괄 핸들러의 500 이다): {failures}"
    assert result["status"] == 429, f"동시 발급이 429 가 아니다: {result}"
    assert result["body"]["code"] == "INVITE_RATE_LIMITED"


class _ConsumingInvitationRepository(PostgresStoreInvitationRepository):
    """`find_all` 이 돌아온 **직후**, 다른 트랜잭션이 그 초대를 소비하고 커밋한다.

    읽기(잠그지 않는다)와 `update` 의 `FOR UPDATE` 사이가 이 판이 새로 연 창이다. 스레드로
    재면 그 창에 정확히 들어갈 보장이 없어서 seam 을 쓴다 — 별도 커넥션이라 실제로 다른
    트랜잭션이고, 커밋까지 마친 뒤 돌아오므로 이어지는 락 SELECT 는 소비된 행을 본다.
    """

    def __init__(self, session_factory, *, eng):
        super().__init__(session_factory)
        self._engine = eng
        self._fired = False

    def find_all(self, **kwargs):
        found = super().find_all(**kwargs)
        if not self._fired and found:
            self._fired = True
            with self._engine.begin() as conn:
                conn.execute(
                    text("update store_invitations set used_at = now() where id = :id"),
                    {"id": found[0].id},
                )
        return found


def _consuming_wiring(eng):
    session_factory = sessionmaker(create_engine(DB_URL))
    return (
        _ConsumingInvitationRepository(session_factory, eng=eng),
        PostgresStoreRepository(session_factory),
        PostgresStoreQueries(session_factory),
        SqlAlchemyUnitOfWork(session_factory),
    )


def test_i16_revoke_does_not_stamp_an_invitation_consumed_in_the_meantime(engine):
    """폐기가 그 사이 소비된 초대에 `revoked_at` 을 찍으면 안 된다 — 그리고 세지도 않는다.

    구 원자 `revoke` 는 한 문장 조건부 UPDATE 였고 `WHERE` 에 `used_at IS NULL` 이 있어서
    이 경쟁이 0행(= `revoked_count` 0)으로 끝났다. 정본 U 로 접히면서 그 질문이 엔티티로
    올라왔고, `revoke()` 가 `revoked_at is None` 만 보던 동안은 **이미 쓰인 행에 폐기가
    찍혔다.** 그러면 다음 소비 시도의 에러 코드가 `INVITE_ALREADY_USED` 가 아니라
    `INVITE_REVOKED` 로 바뀐다(`ensure_usable` 이 폐기를 먼저 본다) — 소비 유스케이스가
    "판정 순서가 곧 에러 코드 계약" 이라고 못박은 그 계약이 경쟁에서만 어긋난다.

    `revoked_count` 도 함께 잰다. 후보 수(`len(live)`)를 세면 살아 있는 키를 껐다고
    거짓 보고한다 — 세는 값은 **잠근 뒤의 판정 결과**여야 한다.
    """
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
            {"id": uuid4(), "s": _STORE_ID, "h": _hash_key("RACEREVK")},
        )
    invitation_repo, _store_repo, queries, uow = _consuming_wiring(engine)

    revoked = RevokeStoreInvitationUsecase(invitation_repo, queries).execute(store_id=_STORE_ID)

    with engine.connect() as conn:
        row = (
            conn.execute(
                text("select used_at, revoked_at from store_invitations where store_id = :s"),
                {"s": _STORE_ID},
            )
            .mappings()
            .one()
        )
    assert row["used_at"] is not None, "seam 이 소비를 커밋하지 못했다 — 창이 안 열렸다"
    assert row["revoked_at"] is None, "이미 쓰인 초대에 폐기가 찍혔다"
    assert revoked.revoked_count == 0, "안 끈 것을 껐다고 셌다"


def test_i17_reissue_does_not_stamp_an_invitation_consumed_in_the_meantime(engine):
    """재발급 경로에도 같은 창이 있다 — 선행 폐기가 그 사이 소비된 행을 건드리면 안 된다.

    소비된 행은 이미 부분 UNIQUE 슬롯을 비웠으므로 새 INSERT 는 그대로 지나간다.
    `revoke()` 가 그 행을 건드리면 used+revoked 라는 없는 상태가 남는다.
    """
    consumed_hash = _hash_key("RACEISSU")
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into store_invitations
                    (id, store_id, code_hash, invite_role, expires_at, created_at)
                values
                    (:id, :s, :h, 'owner', now() + interval '7 days', now() - interval '1 hour')
                """
            ),
            {"id": uuid4(), "s": _STORE_ID, "h": consumed_hash},
        )
    invitation_repo, store_repo, _queries, uow = _consuming_wiring(engine)

    issued = CreateStoreInvitationUsecase(
        StoreInvitationIssueService(invitation_repo),
        store_repo,
        uow,
        invite_code_hash_secret=INVITE_SECRET,
    ).execute(store_id=_STORE_ID, created_by_member_id=str(_MEMBER_ID))

    assert issued.connection_key
    with engine.connect() as conn:
        old = (
            conn.execute(
                text("select used_at, revoked_at from store_invitations where code_hash = :h"),
                {"h": consumed_hash},
            )
            .mappings()
            .one()
        )
        fresh = conn.execute(
            text(
                """
                select count(*) from store_invitations
                where store_id = :s and used_at is null and revoked_at is null
                """
            ),
            {"s": _STORE_ID},
        ).scalar_one()
    assert old["used_at"] is not None, "seam 이 소비를 커밋하지 못했다 — 창이 안 열렸다"
    assert old["revoked_at"] is None, "이미 쓰인 초대에 폐기가 찍혔다"
    assert fresh == 1, "새 연결 키가 안 생겼거나 둘이 됐다"


class _PeakCheckouts:
    """블록이 도는 동안 이 엔진 풀에서 **동시에** 나가 있던 커넥션의 최대치.

    `pool.checkedout()` 을 나중에 한 번 재면 안 된다 — 최대치는 순간값이고, 유스케이스가
    끝난 뒤에는 이미 전부 돌아와 있다. 그래서 풀 이벤트로 오르내림을 그대로 센다.
    """

    def __init__(self, eng):
        self._engine = eng
        self.current = 0
        self.peak = 0

    def _out(self, *_args):
        self.current += 1
        self.peak = max(self.peak, self.current)

    def _in(self, *_args):
        self.current -= 1

    def __enter__(self):
        event.listen(self._engine, "checkout", self._out)
        event.listen(self._engine, "checkin", self._in)
        return self

    def __exit__(self, *_exc):
        event.remove(self._engine, "checkout", self._out)
        event.remove(self._engine, "checkin", self._in)
        return False


def _wiring_on(eng):
    """`_wiring` 과 같은 배선을 **주어진 엔진 위에** 세운다 — 풀을 재려면 그 엔진을 쥐어야 한다."""
    session_factory = sessionmaker(eng)
    return (
        PostgresStoreInvitationRepository(session_factory),
        PostgresStoreRepository(session_factory),
        PostgresStoreQueries(session_factory),
        PostgresMemberRepository(session_factory, MembershipRulesService()),
        PostgresMembershipRepository(session_factory, MembershipRulesService()),
        SqlAlchemyUnitOfWork(session_factory),
    )


def test_i18_issue_holds_one_connection_at_a_time(engine):
    """발급 한 번이 커넥션을 **동시에 둘** 쥐면 안 된다.

    UoW 가 세션 하나를 쥔 채로 그 안의 읽기 슬롯이 `session_factory()` 를 직접 열면 요청
    하나가 커넥션을 둘 잡는다. 엔진 풀은 size 5 + overflow 10 = 15 이고 `pool_timeout` 은
    기본 30초라 — 동시 15요청이 각자 UoW 커넥션을 쥐면 두 번째를 아무도 못 얻어 전부
    30초 뒤 `TimeoutError: QueuePool limit … reached` → 500 이 된다. 부하가 사라져도 대기가
    서로를 먹여 회복이 늦다.

    NOTE **읽기가 UoW 커넥션보다 앞서면 이 그물에 안 걸린다.** 빌렸다 돌려준 뒤에 UoW 가
    잡으면 동시 보유는 1이다. 발급이 걸리는 이유는 **첫 문장이 이미 합류하는 읽기**
    (`StoreRepository.find` — `read_tx`)여서, 그 순간 UoW 세션이 커넥션을 쥐고 그 뒤의
    `find_all` 이 두 번째를 잡기 때문이다. 그래서 이 그물은 "합류 안 하는 읽기가 하나라도
    남으면" 이 아니라 "합류하는 읽기 **뒤에** 안 하는 읽기가 오면" 을 잰다 — 오늘 그 모양인
    운영 경로가 발급과 소비 둘이다(소비는 `JoinStoreUsecase`, 아래 i19).

    풀을 실제로 말리는 재현(15스레드 × 30초)은 안 한다 — 느리고, 원인은 "동시에 둘을 쥔다"
    한 줄이다. 그 한 줄을 직접 잰다.
    """
    invitation_repo, store_repo, _queries, _members, _memberships, uow = _wiring_on(engine)
    usecase = CreateStoreInvitationUsecase(
        StoreInvitationIssueService(invitation_repo),
        store_repo,
        uow,
        invite_code_hash_secret=INVITE_SECRET,
    )

    with _PeakCheckouts(engine) as peak:
        usecase.execute(store_id=_STORE_ID, created_by_member_id=str(_MEMBER_ID))

    assert peak.peak == 1, f"발급 하나가 커넥션을 {peak.peak}개 동시에 쥐었다"


def test_i19_redeem_holds_one_connection_at_a_time(engine):
    """소비 한 번도 커넥션을 동시에 둘 쥐면 안 된다 — 근거는 i18 과 같다.

    이쪽은 `find_by` → `StoreRepository.find`(합류) → `MemberRepository.find` 순이라,
    합류하는 읽기 **뒤에** 오는 회원 조회가 두 번째 커넥션을 잡던 자리다.
    """
    client = _build_client(_MEMBER_ID)
    issue_res = client.post(f"/api/v1/dashboard/stores/{_STORE_ID}/invitations")
    assert issue_res.status_code == 200, issue_res.text
    key = issue_res.json()["data"]["connection_key"]

    invitation_repo, store_repo, _queries, member_repo, membership_repo, uow = _wiring_on(engine)
    usecase = JoinStoreUsecase(
        invitation_repo,
        store_repo,
        member_repo,
        MembershipGrantService(membership_repo),
        uow,
        _FixedClaims(_MEMBER_ID),
        _StubSessionTokens(),
        invite_code_hash_secret=INVITE_SECRET,
    )

    with _PeakCheckouts(engine) as peak:
        usecase.execute(join_store_token="t", invite_code=key)

    assert peak.peak == 1, f"소비 하나가 커넥션을 {peak.peak}개 동시에 쥐었다"


def test_i20_a_failed_grant_does_not_burn_the_invitation(engine):
    """**소진만 커밋되고 소속이 안 생기는 창**을 닫았는지 잰다(소비 usecase docstring).

    소비는 `update(use)`(소진 표시) → `MembershipGrantService.grant`(소속 부여) 순서다. 그 둘이
    갈리면 초대는 탔는데 소속이 없는 회원이 남고, 그 키는 두 번 다시 못 쓴다.

    부여를 **자연스럽게** 실패시킨다: `_OWNER_MEMBER_ID` 는 `_OWNER_STORE_ID` 의 **유일한**
    활성 owner 다. 거기에 staff 초대를 들이밀면 부여가 그를 staff 로 덮어쓰려 하고, 그
    순간 U 슬롯의 저장 시점 불변식 ①(마지막 owner 방어)이 `LAST_OWNER_FORBIDDEN`(409)로
    막는다 — **UPDATE 문을 발행하기 전**의 파이썬 예외라 DB 트랜잭션이 오염되지 않으므로,
    경계가 커밋으로 바뀌면 소진 표시가 **실제로 커밋된다**(PK 위반 같은 DB 오류로
    실패시키면 그 갈래가 안 재진다 — 세션이 이미 죽어 커밋도 실패하므로 롤백을 지워도
    결과가 같다).

    NOTE **2026-08-06 에 실패 수단이 바뀌었다.** 전에는 같은 픽스처가
    `ACTIVE_MEMBERSHIP_ROLE_CONFLICT` 로 걸렸는데, 그 규칙("부여로는 역할을 못 바꾼다")을
    걷으면서(백로그 Q) 부여가 덮어쓰게 됐다. 재는 것은 그대로 원자성이고, 실패를 만드는
    수단만 갈렸다 — 마침 같은 픽스처가 다른 불변식에 걸린다.

    **뮤테이션 실측(2026-08-02):** ① `write_tx` 합류 분기 제거 · ②
    `SqlAlchemyUnitOfWork.__exit__` 롤백→커밋 · ③ usecase 의 `with` 벗기기 —
    셋 다 `used_at` 이 남아 여기서 빨개진다.
    """
    conflicting_key = "CONFLICT23456789"
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into store_invitations
                    (id, store_id, code_hash, invite_role, expires_at)
                values
                    (:id, :s, :h, 'staff', now() + interval '7 days')
                """
            ),
            {"id": uuid4(), "s": _OWNER_STORE_ID, "h": _hash_key(conflicting_key)},
        )

    with pytest.raises(AppException) as exc_info:
        _make_redeem(_OWNER_MEMBER_ID).execute(join_store_token="t", invite_code=conflicting_key)

    assert exc_info.value.error_code == MembershipErrorCode.LAST_OWNER_FORBIDDEN
    with engine.connect() as conn:
        used_at = conn.execute(
            text("select used_at from store_invitations where code_hash = :h"),
            {"h": _hash_key(conflicting_key)},
        ).scalar()
        roles = dict(
            conn.execute(
                text("select member_id, store_role from memberships where store_id = :s"),
                {"s": _OWNER_STORE_ID},
            ).all()
        )
    assert used_at is None, "부여가 실패했는데 소진 표시가 커밋됐다 — 키가 탔고 소속은 없다"
    # 기존 소속도 그대로다(조립이 쓰기 갈래에 아예 안 들어갔다는 확인).
    assert roles == {_OWNER_MEMBER_ID: "owner"}

    # 키가 안 탔다는 것의 의미: 역할 충돌이 없는 회원은 그 키로 지금도 합류할 수 있다.
    with engine.begin() as conn:
        _seed_member(conn, _STAFF_MEMBER_ID)
    redeemed = _make_redeem(_STAFF_MEMBER_ID).execute(join_store_token="t", invite_code=conflicting_key)
    assert redeemed.store_role == "staff"
