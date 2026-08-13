"""TG-151 통합 테스트 — POST /dashboard/stores 매장 생성 API.

로컬 Postgres(compose)가 떠 있고 `control_policies` 테이블이 있을 때만 실행 — 아니면 skip.
(매장 생성이 기본 제어정책을 같은 트랜잭션에서 함께 넣으므로 이 테이블이 실제 의존 대상이다.
 원래는 `control_overrides` 존재를 `20260703_0001` 적용 여부의 대리 신호로 썼는데,
 그 테이블이 `20260727_0001`에서 사라져 이 가드가 조용한 skip이 될 뻔했다.)
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.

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
from app.core.adapters.outbound.persistence.sqlalchemy_unit_of_work import SqlAlchemyUnitOfWork
from app.core.adapters.outbound.persistence.repositories.postgres_store_invitation_repository import (
    PostgresStoreInvitationRepository,
)
from app.core.adapters.inbound.dashboard_router import dashboard_router
from app.core.adapters.outbound.persistence.queries.postgres_store_queries import PostgresStoreQueries
from app.core.adapters.outbound.persistence.repositories.postgres_store_repository import (
    PostgresStoreRepository,
)
from app.core.domain.services.membership.store_invitation_issue_service import (
    StoreInvitationIssueService,
)
from app.core.application.membership.create_store_invitation_usecase import (
    CreateStoreInvitationUsecase,
)
from app.core.application.store import CreateStoreUsecase, ListStoresUsecase
from app.core.ports.external.dashboard_auth import DashboardSession
from app.common.dependencies import (
    get_create_store_usecase,
    get_create_store_invitation_usecase,
    get_dashboard_admin_session,
    get_dashboard_list_stores_usecase,
)

from tests.integration.conftest import make_integration_engine


from tests.integration.conftest import DB_URL

INVITE_SECRET = "integration-invite-secret"
FAKE_SESSION = DashboardSession(
    member_id="11111111-1111-7111-8111-111111111111",
    email="test@test.com",
    is_platform_admin=True,
)

# 테스트에서 생성한 매장 이름 (정리용)
_TEST_STORE_NAME = "TG151 통합테스트 매장"


def _make_engine():
    return make_integration_engine(
        DB_URL, required_tables={"control_policies": "migration 20260606_0001 not applied yet"}
    )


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
    store_repo = PostgresStoreRepository(sessionmaker(create_engine(DB_URL)))
    invitation_repo = PostgresStoreInvitationRepository(sessionmaker(create_engine(DB_URL)))
    # 매장 생성이 초대 발급과 한 트랜잭션이라 UoW 를 함께 받는다(08 문서 7판).
    # 저장소마다 sessionmaker 가 달라도 된다 — `write_tx` 가 UoW 가 세운 주변 세션에
    # 합류하므로, 경계 안에서는 모두 같은 세션을 쓴다.
    create_uc = CreateStoreUsecase(
        store_repo,
        StoreInvitationIssueService(invitation_repo),
        SqlAlchemyUnitOfWork(sessionmaker(create_engine(DB_URL))),
        invite_code_hash_secret=INVITE_SECRET,
    )
    invitation_uc = CreateStoreInvitationUsecase(
        StoreInvitationIssueService(invitation_repo),
        store_repo,
        SqlAlchemyUnitOfWork(sessionmaker(create_engine(DB_URL))),
        invite_code_hash_secret=INVITE_SECRET,
    )
    list_uc = ListStoresUsecase(PostgresStoreQueries(sessionmaker(create_engine(DB_URL))))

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


def test_c1b_new_store_starts_with_an_empty_region_and_onboarding_status(client: TestClient):
    """ "신규 매장의 지역은 빈 문자열" 업무 규칙이 **실 DB 행까지** 도달하는지.

    2026-08-01 전까지 이 규칙은 어댑터 SQL 의 `region=""` 리터럴이었고 **아무도 안 쟀다**
    — 지워도 전건 초록이었다. 이제 정본은 `Store.register` 이고,
    엔티티 쪽 그물(`tests/unit/test_store_entity.py`)과 여기가 양끝을 잡는다:
    엔티티가 정한 값이 정말 그 컬럼에 실리는지는 실 DB 만 안다(컬럼이 NOT NULL 이다).
    """
    res = client.post(
        "/api/v1/dashboard/stores",
        json={"name": _TEST_STORE_NAME, "store_type": "카페"},
    )
    assert res.status_code == 201
    store_id = res.json()["data"]["id"]

    engine = _make_engine()
    try:
        with engine.connect() as conn:
            row = (
                conn.execute(
                    text("select region, status, created_at, updated_at from stores where id = :id"),
                    {"id": store_id},
                )
                .mappings()
                .first()
            )
    finally:
        engine.dispose()

    assert row is not None
    assert row["region"] == ""
    assert row["status"] == "ONBOARDING"
    # 시각은 **DB 시계**다(`server_default now()`). 엔티티가 값을 들고 오지만 저장을
    # 지시하지 않는다 — 매장 목록 정렬 키라 앱 시계와 섞이면 안 된다(clock 규약 §6 (b)).
    assert row["created_at"] is not None
    assert row["updated_at"] is not None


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
