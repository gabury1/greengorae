"""TG-151 통합 테스트 — POST /dashboard/stores 매장 생성 API.

로컬 Postgres(compose)가 떠 있을 때만 실행. 없으면 pytest.skip.

시나리오:
  C1  POST /dashboard/stores — 정상 생성 → 201 + id/name 반환
  C2  POST /dashboard/stores — name 누락 → 422
  C3  POST then GET /dashboard/stores — 생성 후 목록에 포함 확인
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.common.error.error_handler import register_error_handlers
from app.core.adapters.outbound.persistence.postgres_member_repository import PostgresMemberRepository
from app.core.adapters.inbound.dashboard_router import dashboard_router
from app.core.adapters.outbound.persistence.postgres_repo import PostgresRepository
from app.core.application.member.create_store_invitation_usecase import (
    CreateStoreInvitationUsecase,
)
from app.core.application.store.create_store_usecase import CreateStoreUsecase
from app.core.application.store.list_stores_usecase import ListStoresUsecase
from app.core.ports.external.dashboard_auth import DashboardAdminSession
from app.common.dependencies import (
    get_create_store_usecase,
    get_create_store_invitation_usecase,
    get_dashboard_admin_session,
    get_dashboard_list_stores_usecase,
)

DB_URL = "postgresql+psycopg://tempio:tempio@localhost:5432/tempio"
INVITE_SECRET = "integration-invite-secret"
FAKE_SESSION = DashboardAdminSession(
    member_id="11111111-1111-7111-8111-111111111111",
    email="test@test.com",
)

# 테스트에서 생성한 매장 이름 (정리용)
_TEST_STORE_NAME = "TG151 통합테스트 매장"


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
                        WHERE table_name = 'control_overrides'
                    )
                    """
                )
            ).scalar()
            if not exists:
                pytest.skip("control_overrides table not found — migration 20260703_0001 not applied yet")
    except Exception:
        pytest.skip("local postgres unavailable")
    return engine


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                DELETE FROM control_policies
                WHERE store_id IN (
                    SELECT id FROM stores WHERE name = :name
                )
                """
            ),
            {"name": _TEST_STORE_NAME},
        )
        conn.execute(
            text(
                """
                DELETE FROM store_invitations
                WHERE store_id IN (
                    SELECT id FROM stores WHERE name = :name
                )
                """
            ),
            {"name": _TEST_STORE_NAME},
        )
        conn.execute(
            text("DELETE FROM stores WHERE name = :name"),
            {"name": _TEST_STORE_NAME},
        )


def _build_client(engine) -> TestClient:
    repo = PostgresRepository(DB_URL)
    auth_repo = PostgresMemberRepository(
        sessionmaker(create_engine(DB_URL)), invite_code_hash_secret=INVITE_SECRET
    )
    create_uc = CreateStoreUsecase(repo)
    invitation_uc = CreateStoreInvitationUsecase(auth_repo)
    list_uc = ListStoresUsecase(repo)

    app = FastAPI()
    register_error_handlers(app)
    app.include_router(dashboard_router, prefix="/api/v1")

    app.dependency_overrides[get_dashboard_admin_session] = lambda: FAKE_SESSION
    app.dependency_overrides[get_create_store_usecase] = lambda: create_uc
    app.dependency_overrides[get_create_store_invitation_usecase] = lambda: invitation_uc
    app.dependency_overrides[get_dashboard_list_stores_usecase] = lambda: list_uc

    return TestClient(app)


@pytest.fixture()
def client():
    engine = _make_engine()
    _cleanup(engine)
    cli = _build_client(engine)
    yield cli
    _cleanup(engine)
    engine.dispose()


# ────────────────────────────────────────────────────────────────────────────
# C1: 정상 생성 → 201
# ────────────────────────────────────────────────────────────────────────────


def test_c1_create_store_returns_201(client: TestClient):
    res = client.post(
        "/api/v1/dashboard/stores",
        json={"name": _TEST_STORE_NAME, "store_type": "카페"},
    )
    assert res.status_code == 201
    body = res.json()
    assert body["status"] == 200
    data = body["data"]
    assert data["name"] == _TEST_STORE_NAME
    assert "id" in data and len(data["id"]) > 0

    engine = _make_engine()
    try:
        with engine.connect() as conn:
            row = (
                conn.execute(
                    text(
                        """
                    select min_target_temp, max_target_temp, default_target_temp
                    from control_policies
                    where store_id = :store_id
                      and aircon_id is null
                      and status = 'ACTIVE'
                    """
                    ),
                    {"store_id": data["id"]},
                )
                .mappings()
                .first()
            )
    finally:
        engine.dispose()

    assert row is not None
    assert float(row["min_target_temp"]) == 24.0
    assert float(row["max_target_temp"]) == 26.0
    assert float(row["default_target_temp"]) == 25.0


# ────────────────────────────────────────────────────────────────────────────
# C2: name 누락 → 422
# ────────────────────────────────────────────────────────────────────────────


def test_c2_missing_name_returns_422(client: TestClient):
    res = client.post(
        "/api/v1/dashboard/stores",
        json={"store_type": "카페"},
    )
    assert res.status_code == 422


# ────────────────────────────────────────────────────────────────────────────
# C3: 생성 후 GET /stores 목록에 포함
# ────────────────────────────────────────────────────────────────────────────


def test_c3_created_store_appears_in_list(client: TestClient):
    create_res = client.post(
        "/api/v1/dashboard/stores",
        json={"name": _TEST_STORE_NAME, "store_type": "PC방", "address": "서울 강남구"},
    )
    assert create_res.status_code == 201
    created_id = create_res.json()["data"]["id"]

    list_res = client.get("/api/v1/dashboard/stores")
    assert list_res.status_code == 200
    items = list_res.json()["data"]["items"]
    ids = [item["id"] for item in items]
    assert created_id in ids


def test_c4_create_store_can_issue_owner_invitation(client: TestClient):
    res = client.post(
        "/api/v1/dashboard/stores",
        json={
            "name": _TEST_STORE_NAME,
            "store_type": "카페",
            "issue_owner_invitation": True,
        },
    )

    assert res.status_code == 201, res.text
    data = res.json()["data"]
    key = data["owner_invitation"]["connection_key"]
    assert len(key) == 8
    assert data["owner_invitation"]["invite_role"] == "owner"

    engine = _make_engine()
    try:
        with engine.connect() as conn:
            row = (
                conn.execute(
                    text(
                        """
                    select si.code_hash, si.revoked_at, si.used_at
                    from store_invitations si
                    join stores s on s.id = si.store_id
                    where s.name = :name
                    """
                    ),
                    {"name": _TEST_STORE_NAME},
                )
                .mappings()
                .first()
            )
    finally:
        engine.dispose()
    assert row is not None
    assert row["code_hash"] != key
    assert row["revoked_at"] is None
    assert row["used_at"] is None
