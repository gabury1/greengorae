"""매장 버킷 필터 실 DB 테스트 — DB 해시로 가른 몫이 매장을 빠짐없이, 겹치지 않게 나누는가.

해시는 DB 함수(`hashtext`)라 가짜 저장소로는 잴 수 없다. 로컬 Postgres 가 없으면 skip 이고,
`TEMPIO_REQUIRE_DB=1` 이면 실패한다(`tests/integration/conftest.py`).
"""

from __future__ import annotations

from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.repositories.postgres_store_repository import (
    PostgresStoreRepository,
)
from app.core.ports.repositories.store_repository import Bucket
from tests.integration.conftest import DB_URL, make_integration_engine

STORE_IDS = [UUID(f"019700ff-0000-7000-8000-0000000b{n:04x}") for n in range(12)]


@pytest.fixture()
def repository():
    engine = make_integration_engine(DB_URL)
    _cleanup(engine)
    with engine.begin() as conn:
        for store_id in STORE_IDS:
            conn.execute(
                text(
                    """
                    insert into stores (id, name, address, region, store_type, status)
                    values (:id, '버킷 테스트 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                    """
                ),
                {"id": str(store_id)},
            )
    yield PostgresStoreRepository(sessionmaker(engine))
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("delete from stores where id = any(:ids)"), {"ids": [str(i) for i in STORE_IDS]})


def _ours(stores) -> set[UUID]:
    # 다른 테스트가 남긴 매장이 있어도 이 파일이 심은 매장만 본다.
    return {store.id for store in stores} & set(STORE_IDS)


def test_buckets_cover_every_store_exactly_once(repository):
    shares = [_ours(repository.find_all(bucket=Bucket(k=k, buckets=4))) for k in range(4)]

    assert sorted(store_id for share in shares for store_id in share) == sorted(STORE_IDS)


def test_a_single_bucket_is_every_store(repository):
    assert _ours(repository.find_all(bucket=Bucket(k=0, buckets=1))) == set(STORE_IDS)


def test_the_same_bucket_gives_the_same_stores_every_time(repository):
    first = _ours(repository.find_all(bucket=Bucket(k=1, buckets=3)))

    assert _ours(repository.find_all(bucket=Bucket(k=1, buckets=3))) == first
