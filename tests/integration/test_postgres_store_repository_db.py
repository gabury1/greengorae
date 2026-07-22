"""postgres_store_repository 실 DB 통합 테스트.

가짜 세션 단위 테스트는 SQL 문자열만 보므로 실제 컬럼/타입 불일치를 잡지 못한다.
로컬 Postgres(compose)가 떠 있을 때만 실행되고, 없으면 skip된다.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.postgres_store_repository import PostgresStoreRepository

DB_URL = "postgresql+psycopg://tempio:tempio@localhost:5432/tempio"

STORE_ID = UUID("019700ff-0000-7000-8000-0000000000e1")


@pytest.fixture()
def engine():
    engine = create_engine(DB_URL)
    try:
        with engine.connect() as conn:
            conn.execute(text("select 1"))
    except Exception:
        pytest.skip("local postgres unavailable")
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
    with engine.begin() as conn:
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})


def test_store_exists_true_for_seeded_store(engine):
    repo = PostgresStoreRepository(sessionmaker(engine))

    assert repo.store_exists(STORE_ID) is True


def test_store_exists_false_for_unknown_id(engine):
    repo = PostgresStoreRepository(sessionmaker(engine))

    assert repo.store_exists(uuid4()) is False
