"""`20261205_0001` 이 틱 부분 인덱스를 올리고 내리는지 — 실 DB 통합 테스트.

공유 DB 의 `public` 인덱스를 지웠다 세우면 그 인덱스를 재는 형제 테스트가 거짓 실패한다.
그래서 `20261019_0001` 테스트처럼 버리는 스키마에 같은 이름의 표를 세우고 `search_path` 를
돌려 마이그레이션을 돌린다. `CONCURRENTLY` 는 트랜잭션 안에서 못 돌아 롤백으로 못 치우므로 끝에
스키마째 지운다.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from tests.integration.conftest import DB_URL, make_integration_engine


def _migration_module():
    path = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "20261205_0001_tick_at_index.py"
    spec = importlib.util.spec_from_file_location("migration_20261205_0001", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def scratch() -> Iterator[tuple[Engine, str]]:
    engine = make_integration_engine(DB_URL)
    schema = f"tick_idx_{uuid4().hex[:12]}"
    with engine.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
        conn.execute(
            text(
                f"CREATE TABLE {schema}.device_commands ("
                " id uuid, aircon_id uuid, status text, tick_at timestamptz,"
                " acked_at timestamptz, created_at timestamptz)"
            )
        )
    try:
        yield engine, schema
    finally:
        with engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        engine.dispose()


def _run(conn: Connection, schema: str, direction: str) -> None:
    conn.execute(text(f"SET search_path TO {schema}"))
    conn.commit()
    with Operations.context(MigrationContext.configure(conn)):
        getattr(_migration_module(), direction)()


def _index_defs(conn: Connection, schema: str) -> dict[str, str]:
    rows = conn.execute(
        text("select indexname, indexdef from pg_indexes where schemaname = :schema"), {"schema": schema}
    )
    return {row.indexname: row.indexdef for row in rows}


def test_upgrade_builds_the_partial_index_and_downgrade_drops_it(scratch) -> None:
    engine, schema = scratch
    module = _migration_module()

    with engine.connect() as conn:
        _run(conn, schema, "upgrade")
    with engine.connect() as conn:
        defs = _index_defs(conn, schema)
    assert "(aircon_id, tick_at)" in defs[module._TICK_INDEX]
    assert "WHERE (tick_at IS NOT NULL)" in defs[module._TICK_INDEX]

    with engine.connect() as conn:
        _run(conn, schema, "downgrade")
    with engine.connect() as conn:
        assert _index_defs(conn, schema) == {}


def test_upgrade_reruns_when_an_index_was_built_by_hand_first(scratch) -> None:
    engine, schema = scratch
    module = _migration_module()
    with engine.begin() as conn:
        conn.execute(
            text(
                f"CREATE INDEX {module._TICK_INDEX} ON {schema}.device_commands (aircon_id, tick_at)"
                " WHERE tick_at IS NOT NULL"
            )
        )

    with engine.connect() as conn:
        _run(conn, schema, "upgrade")

    with engine.connect() as conn:
        assert set(_index_defs(conn, schema)) == {module._TICK_INDEX}
