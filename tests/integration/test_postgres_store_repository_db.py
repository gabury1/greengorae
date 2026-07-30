"""postgres_store_repository 실 DB 통합 테스트.

가짜 세션 단위 테스트는 SQL 문자열만 보므로 실제 컬럼/타입 불일치를 잡지 못한다.
로컬 Postgres(compose)가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.postgres_store_queries import PostgresStoreQueries
from app.core.adapters.outbound.persistence.postgres_store_repository import PostgresStoreRepository

from tests.integration.conftest import make_integration_engine


DB_URL = "postgresql+psycopg://tempio:tempio@localhost:5432/tempio"

STORE_ID = UUID("019700ff-0000-7000-8000-0000000000e1")
LIVE_OWNER_ID = UUID("019700ff-0000-7000-8000-0000000000e2")
SUSPENDED_OWNER_ID = UUID("019700ff-0000-7000-8000-0000000000e3")


@pytest.fixture()
def engine():
    engine = make_integration_engine(DB_URL)
    _cleanup(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into stores (id, name, address, region, store_type, status)
                values (:id, '매장저장소 테스트 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    member_ids = [str(LIVE_OWNER_ID), str(SUSPENDED_OWNER_ID)]
    with engine.begin() as conn:
        conn.execute(text("delete from memberships where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from members where id = any(:ids)"), {"ids": member_ids})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})


def _seed_owner(conn, member_id: UUID, *, member_status: str) -> None:
    conn.execute(
        text(
            """
            insert into members (id, name, oauth_provider, oauth_subject, status)
            values (:id, :name, 'google', :subject, :status)
            """
        ),
        {
            "id": str(member_id),
            "name": f"owner-{member_status}",
            "subject": f"store-repo:{member_id}",
            "status": member_status,
        },
    )
    conn.execute(
        text(
            """
            insert into memberships (id, member_id, store_id, store_role, status)
            values (:id, :member_id, :store_id, 'owner', 'active')
            """
        ),
        {"id": str(uuid4()), "member_id": str(member_id), "store_id": str(STORE_ID)},
    )


def test_owner_list_excludes_members_who_are_not_usable(engine):
    """정지된 회원은 owner 목록에 뜨지 않는다.

    소속(membership)만 active 인지 보면, 정지·탈퇴한 회원이 화면에는 owner 로 뜨는데
    "마지막 owner 를 지울 수 없다" 방어(`membership_helpers._fetch_has_last_owner_conflict`)는
    같은 사람을 owner 로 세지 않는다 — 화면엔 있는데 시스템은 없다고 보는 상태가 된다.
    두 판정이 같은 조건을 봐야 한다.
    """
    with engine.begin() as conn:
        _seed_owner(conn, LIVE_OWNER_ID, member_status="active")
        _seed_owner(conn, SUSPENDED_OWNER_ID, member_status="suspended")

    queries = PostgresStoreQueries(sessionmaker(engine))
    detail = queries.get_store_detail(str(STORE_ID))

    assert detail is not None
    owner_ids = {owner.member_id for owner in detail.owners}
    assert str(LIVE_OWNER_ID) in owner_ids
    assert str(SUSPENDED_OWNER_ID) not in owner_ids


def test_store_exists_true_for_seeded_store(engine):
    repo = PostgresStoreRepository(sessionmaker(engine))

    assert repo.store_exists(STORE_ID) is True


def test_store_exists_false_for_unknown_id(engine):
    repo = PostgresStoreRepository(sessionmaker(engine))

    assert repo.store_exists(uuid4()) is False
