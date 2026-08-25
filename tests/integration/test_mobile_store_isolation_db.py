"""매장 격리(멀티테넌시) 통합 테스트 — 사장은 자기 매장만 본다.

로컬 Postgres(compose)가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.

시나리오 (GET /auth/me = 세션이 매장을 어떻게 식별하는지의 경계):
  T1  사장 A 토큰 → A 매장, 사장 B 토큰 → B 매장 (서로 안 섞임)
  T2  A가 B 매장을 가리키는 (서명 유효) 토큰 → 거부: A는 B의 멤버가 아님
      = 클라이언트가 store_id를 못 넘기는 것과 별개로, 세션 계층에서 실 SQL로 막힌다
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.common.dependencies import resolve_mobile_session_usecase
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.adapters.outbound.auth.jwt_auth_token_service import JwtAuthTokenService
from app.core.adapters.outbound.persistence.queries.postgres_session_queries import PostgresSessionQueries
from app.core.application.auth import ResolveMobileSessionUsecase
from app.core.domain.services.auth.session_gate_service import SessionGateService
from app.core.ports.external.auth_token import AccessTokenClaims

from tests.integration.conftest import make_integration_engine


from tests.integration.conftest import DB_URL

JWT_SECRET = "isolation-test-jwt-secret"

STORE_A, MEMBER_A, MEMBERSHIP_A = uuid4(), uuid4(), uuid4()
STORE_B, MEMBER_B, MEMBERSHIP_B = uuid4(), uuid4(), uuid4()

_tokens = JwtAuthTokenService(secret_key=JWT_SECRET)


def _make_engine():
    return make_integration_engine(DB_URL)


def _seed(conn, member_id, store_id, membership_id, name):
    conn.execute(
        text(
            """
            insert into members (id, name, oauth_provider, oauth_subject, status, created_at, updated_at)
            values (:id, :name, 'kakao', :subject, 'active', now(), now())
            """
        ),
        {"id": member_id, "name": name, "subject": f"iso-{member_id}"},
    )
    conn.execute(
        text(
            """
            insert into stores (id, name, address, region, store_type, status, created_at, updated_at)
            values (:id, :name, '서울', '서울', 'CAFE', 'ACTIVE', now(), now())
            """
        ),
        {"id": store_id, "name": name + " 매장"},
    )
    conn.execute(
        text(
            """
            insert into memberships (id, member_id, store_id, store_role, status)
            values (:id, :m, :s, 'owner', 'active')
            """
        ),
        {"id": membership_id, "m": member_id, "s": store_id},
    )


def _cleanup(engine):
    with engine.begin() as conn:
        for sid in (STORE_A, STORE_B):
            conn.execute(text("delete from memberships where store_id = :s"), {"s": sid})
            conn.execute(text("delete from stores where id = :s"), {"s": sid})
        for mid in (MEMBER_A, MEMBER_B):
            conn.execute(text("delete from members where id = :m"), {"m": mid})


def _token(member_id, store_id):
    return _tokens.issue_access_token(
        AccessTokenClaims(
            member_id=member_id,
            store_id=store_id,
            store_role="owner",
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=15),
        )
    )


@pytest.fixture()
def client():
    engine = _make_engine()
    _cleanup(engine)
    with engine.begin() as conn:
        _seed(conn, MEMBER_A, STORE_A, MEMBERSHIP_A, "사장A")
        _seed(conn, MEMBER_B, STORE_B, MEMBERSHIP_B, "사장B")

    usecase = ResolveMobileSessionUsecase(
        PostgresSessionQueries(sessionmaker(create_engine(DB_URL))),
        _tokens,
        SessionGateService(),
    )
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(api_v1_router)
    app.dependency_overrides[resolve_mobile_session_usecase] = lambda: usecase
    yield TestClient(app)

    _cleanup(engine)
    engine.dispose()


def _me(client, token):
    return client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})


def test_t1_each_owner_sees_only_their_own_store(client):
    res_a = _me(client, _token(MEMBER_A, STORE_A))
    res_b = _me(client, _token(MEMBER_B, STORE_B))

    assert res_a.status_code == 200, res_a.text
    assert res_b.status_code == 200, res_b.text
    store_a = res_a.json()["data"]["store"]
    store_b = res_b.json()["data"]["store"]
    assert store_a["id"] == str(STORE_A)
    assert store_b["id"] == str(STORE_B)
    assert store_a["id"] != store_b["id"]  # 서로 안 섞임


def test_t2_token_pointing_at_other_store_is_rejected(client):
    # 서명은 유효하지만 A는 B 매장의 멤버가 아니다 → 세션 거부(실 SQL 멤버십 조회 None).
    forged = _token(MEMBER_A, STORE_B)

    res = _me(client, forged)

    assert res.status_code != 200, res.text
    assert res.json()["code"] == "AUTH_MEMBERSHIP_NOT_FOUND"
