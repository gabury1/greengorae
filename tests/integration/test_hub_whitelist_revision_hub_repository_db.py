"""`HubRepository.next_whitelist_revision` — 실 DB 통합 테스트.

`hubs.whitelist_revision` 은 `HubRow` 에 선언돼 있지 않다(`orm/device.py` 의 `HubRow`
NOTE 참조) — 이 슬롯은 `postgres_hub_repository.py` 의 가벼운 Core 표현
(`_hubs_whitelist_columns`)으로 `UPDATE ... RETURNING` 한 문장을 낸다. 여기서 재는 것은
그 문장의 원자성과 경계값이다 — 로직 자체(순서·삼킴 규칙)는 가짜 저장소를 쓰는
`tests/unit/test_hub_whitelist_service_publish.py` 가 이미 잰다.

로컬 Postgres 가 없으면 skip. 가드 계약은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

import threading
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.common.error import AppException, DeviceErrorCode
from app.core.adapters.outbound.persistence.repositories.postgres_hub_repository import (
    PostgresHubRepository,
)
from app.core.ports.contracts.hub_whitelist import UINT32_MAX

from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

# 이 파일 전용 id 블록.
HUB_MAC = "AA:33:00:00:00:01"
HUB_ID = UUID("019701ce-0000-7000-8000-0000001c0001")


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL, required_tables={"hubs": "20260922_0002_add_hub_whitelist_revision"}
    )
    _cleanup(engine)
    _seed(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _seed(engine) -> None:
    with engine.begin() as conn:
        seed_devices(conn, (HUB_MAC, "HUB"))
        conn.execute(
            text(
                """
                insert into hubs (id, name, mac_address, firmware_version, status)
                values (:id, '허브', :mac, '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(HUB_ID), "mac": HUB_MAC},
        )


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("delete from hubs where id = :id"), {"id": str(HUB_ID)})
        purge_devices(conn, HUB_MAC)


def _repo(engine) -> PostgresHubRepository:
    return PostgresHubRepository(sessionmaker(engine))


def _stored_revision(engine) -> int | None:
    with engine.connect() as conn:
        return conn.execute(
            text("select whitelist_revision from hubs where id = :id"), {"id": str(HUB_ID)}
        ).scalar_one()


def test_a_hub_with_no_prior_revision_uses_the_floor(engine):
    repo = _repo(engine)

    revision = repo.next_whitelist_revision(hub_id=HUB_ID, floor=1000)

    assert revision == 1000
    assert _stored_revision(engine) == 1000


def test_a_second_call_with_the_same_floor_increments_past_it(engine):
    repo = _repo(engine)
    repo.next_whitelist_revision(hub_id=HUB_ID, floor=1000)

    second = repo.next_whitelist_revision(hub_id=HUB_ID, floor=1000)

    assert second == 1001


def test_the_floor_wins_when_it_exceeds_the_previous_plus_one(engine):
    """채번기가 뒤처져 있어도(예: 오래 안 불림) `now` 파생 floor 가 앞서면 floor 가 이긴다."""
    repo = _repo(engine)
    repo.next_whitelist_revision(hub_id=HUB_ID, floor=5)

    revision = repo.next_whitelist_revision(hub_id=HUB_ID, floor=1_000_000)

    assert revision == 1_000_000


def test_the_previous_plus_one_wins_when_it_exceeds_the_floor(engine):
    """직전 발급이 floor 보다 앞서 있으면 채번기가 이긴다 — 뒤로 안 물러난다."""
    repo = _repo(engine)
    repo.next_whitelist_revision(hub_id=HUB_ID, floor=1_000_000)

    revision = repo.next_whitelist_revision(hub_id=HUB_ID, floor=5)

    assert revision == 1_000_001


def test_a_nonexistent_hub_raises_hub_not_found(engine):
    repo = _repo(engine)

    with pytest.raises(AppException) as exc:
        repo.next_whitelist_revision(hub_id=UUID("00000000-0000-0000-0000-000000000000"), floor=1)

    assert exc.value.error_code is DeviceErrorCode.HUB_NOT_FOUND


def test_exceeding_uint32_max_raises_value_error_and_leaves_the_row_unchanged(engine):
    repo = _repo(engine)
    with engine.begin() as conn:
        conn.execute(
            text("update hubs set whitelist_revision = :v where id = :id"),
            {"v": UINT32_MAX, "id": str(HUB_ID)},
        )

    with pytest.raises(ValueError):
        repo.next_whitelist_revision(hub_id=HUB_ID, floor=1)

    assert _stored_revision(engine) == UINT32_MAX


def test_a_direct_check_violation_via_sql_is_rejected(engine):
    """CHECK(`ck_hubs_whitelist_revision_range`)가 UPDATE 경로 밖에서도 지켜진다."""
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(text("update hubs set whitelist_revision = 0 where id = :id"), {"id": str(HUB_ID)})


def test_two_concurrent_calls_yield_distinct_consecutive_revisions(engine):
    """동시에 두 스레드가 부르면 Postgres 의 행 단위 UPDATE 락이 줄 세운다 — 겹치지 않는다."""
    start = threading.Barrier(2)
    results: dict[str, int] = {}

    def _call(key: str) -> None:
        repo = _repo(engine)
        start.wait(timeout=10)
        results[key] = repo.next_whitelist_revision(hub_id=HUB_ID, floor=100)

    threads = [threading.Thread(target=_call, args=("t1",)), threading.Thread(target=_call, args=("t2",))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    values = sorted(results.values())
    assert values == [100, 101], f"연속·서로 다른 값이어야 한다: {results}"
    assert _stored_revision(engine) == 101
