"""`20260922_0002` 이 `hubs` 에 연 `whitelist_revision` 칸 — 실 DB 통합 테스트.

`hubs.whitelist_revision`(bigint)은 허브별 화이트리스트 발행 채번기의 저장 칸이다 —
`Hub` 도메인 엔티티는 이 값을 안 갖는다(`HubRepository.next_whitelist_revision` 이 전용
원자로 읽고 쓴다). 여기서 재는 것은 마이그레이션 DDL 자체다 — 원자의 동작(경합·경계값)은
`tests/integration/test_hub_whitelist_revision_hub_repository_db.py` 가 잰다.

로컬 Postgres 가 없으면 skip. 가드 계약은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

HUB_MAC = "AA:33:00:00:00:F0"
HUB_ID = UUID("019701ce-0000-7000-8000-0000001c0f01")


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL, required_tables={"hubs": "20260922_0002_add_hub_whitelist_revision"}
    )
    _cleanup(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("delete from hubs where mac_address = :mac"), {"mac": HUB_MAC})
        purge_devices(conn, HUB_MAC)


def _insert_hub(conn, *, whitelist_revision: int | None = None) -> None:
    seed_devices(conn, (HUB_MAC, "HUB"))
    conn.execute(
        text(
            """
            insert into hubs (id, name, mac_address, firmware_version, whitelist_revision)
            values (:id, :name, :mac, 'unknown', :revision)
            """
        ),
        {"id": str(HUB_ID), "name": HUB_MAC, "mac": HUB_MAC, "revision": whitelist_revision},
    )


def _migration_module():
    """`20260922_0002` 모듈을 경로로 불러온다 — 숫자로 시작해 `import` 문으로는 못 부른다.

    상수를 이 파일에 베껴 적지 않는 이유는 `test_hub_whitelist_report_migration_db.py`
    와 같다 — 베끼면 마이그레이션이 이름을 바꿔도 이 테스트가 옛 이름을 쥔 채 계속
    초록이다.
    """
    path = Path(__file__).resolve().parents[2] / "migrations" / "versions"
    path = path / "20260922_0002_add_hub_whitelist_revision.py"
    spec = importlib.util.spec_from_file_location("migration_20260922_0002", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _hub_columns(conn) -> set[str]:
    return {
        row.column_name
        for row in conn.execute(
            text(
                """
                select column_name from information_schema.columns
                where table_schema = 'public' and table_name = 'hubs'
                """
            )
        )
    }


def test_up_down_up_round_trip_does_not_lose_the_column(engine) -> None:
    """downgrade → upgrade DDL 을 트랜잭션 하나 안에서 재생하고 끝에 롤백한다.

    `alembic downgrade -1`/`upgrade head` 를 CLI 로 직접 돌리면 이 파일이 공유하는 로컬
    통합 DB 의 스키마를 전역으로 바꿔 동시에 도는 형제 통합 테스트가 거짓 실패한다
    (`tests/integration/conftest.py` 의 DB_URL 주석). Postgres 의 DDL 은 트랜잭션에
    걸리므로 커밋 전까지는 다른 세션에서 안 보이고, 롤백하면 흔적 없이 사라진다.
    """
    module = _migration_module()

    with engine.connect() as conn:
        transaction = conn.begin()
        try:
            before = _hub_columns(conn)
            assert module._COLUMN in before

            conn.execute(text(f"ALTER TABLE {module._TABLE} DROP CONSTRAINT {module._RANGE_CONSTRAINT}"))
            conn.execute(text(f"ALTER TABLE {module._TABLE} DROP COLUMN {module._COLUMN}"))

            after_down = _hub_columns(conn)
            assert module._COLUMN not in after_down

            conn.execute(text(f"ALTER TABLE {module._TABLE} ADD COLUMN {module._COLUMN} bigint"))
            conn.execute(
                text(
                    f"ALTER TABLE {module._TABLE} ADD CONSTRAINT {module._RANGE_CONSTRAINT} "
                    f"CHECK ({module._COLUMN} IS NULL OR "
                    f"{module._COLUMN} BETWEEN 1 AND {module._UINT32_MAX})"
                )
            )

            after_up = _hub_columns(conn)
            assert after_up == before
        finally:
            transaction.rollback()

    with engine.connect() as conn:
        assert _hub_columns(conn) == before


def test_existing_hub_row_survives_with_the_column_null(engine) -> None:
    """기존 허브 행이 이 마이그레이션으로 안 깨진다 — 백필이 없으니 `NULL` 로 선다."""
    with engine.begin() as conn:
        _insert_hub(conn)

    with engine.connect() as conn:
        stored = conn.execute(
            text("select whitelist_revision from hubs where id = :id"), {"id": str(HUB_ID)}
        ).scalar_one()

    assert stored is None


def test_a_value_within_the_uint32_range_round_trips(engine) -> None:
    with engine.begin() as conn:
        _insert_hub(conn, whitelist_revision=4294967295)

    with engine.connect() as conn:
        stored = conn.execute(
            text("select whitelist_revision from hubs where id = :id"), {"id": str(HUB_ID)}
        ).scalar_one()

    assert stored == 4294967295


@pytest.mark.parametrize("bad_value", [0, -1, 4294967296])
def test_check_rejects_values_outside_the_uint32_range(engine, bad_value: int) -> None:
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert_hub(conn, whitelist_revision=bad_value)
