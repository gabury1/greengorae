"""`20261019_0001` 이 중간에 끊긴 뒤 다시 돌 수 있는지 — 실 DB 통합 테스트.

두 인덱스를 `CONCURRENTLY` 로 거느라 `autocommit_block` 안에서 하나씩 커밋된다. 두 번째가
실패하면 첫 인덱스는 이미 서 있고 리비전은 안 올라간다 — 다시 upgrade 할 때 첫 인덱스에서
「이미 있다」로 멈추면 안 된다.

공유 DB 의 `public` 인덱스를 지웠다 세우면 그 인덱스를 재는 형제 통합 테스트
(`test_lookup_indexes_db.py`)가 거짓 실패한다. 그래서 버리는 스키마에 같은 이름의 테이블을
세우고 `search_path` 를 그쪽으로 돌려 마이그레이션을 돌린다 — 마이그레이션은 스키마를 안 붙여
쓰므로 그 스키마의 테이블에 건다. `CONCURRENTLY` 는 트랜잭션 안에서 못 돌아 롤백으로는 못
치우고, 끝에 스키마째 지운다.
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
    """`20261019_0001` 모듈을 경로로 불러온다 — 숫자로 시작해 `import` 문으로는 못 부른다."""
    path = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "20261019_0001_lookup_indexes.py"
    spec = importlib.util.spec_from_file_location("migration_20261019_0001", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def scratch() -> Iterator[tuple[Engine, str]]:
    engine = make_integration_engine(DB_URL)
    schema = f"lookup_idx_{uuid4().hex[:12]}"
    with engine.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
        conn.execute(text(f"CREATE TABLE {schema}.nodes (aircon_id uuid)"))
        conn.execute(text(f"CREATE TABLE {schema}.device_commands (hub_id uuid, payload jsonb)"))
        conn.execute(
            text(f"CREATE TABLE {schema}.sensor_readings (id uuid, node_id uuid, measured_at timestamptz)")
        )
        conn.execute(
            text(
                f"CREATE INDEX ix_sensor_readings_node_measured_at"
                f" ON {schema}.sensor_readings (node_id, measured_at desc)"
            )
        )
    try:
        yield engine, schema
    finally:
        with engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        engine.dispose()


def _upgrade(conn: Connection, schema: str) -> None:
    conn.execute(text(f"SET search_path TO {schema}"))
    conn.commit()
    with Operations.context(MigrationContext.configure(conn)):
        _migration_module().upgrade()


def _valid_indexes(conn: Connection, schema: str) -> set[str]:
    rows = conn.execute(
        text(
            """
            select c.relname from pg_index i
            join pg_class c on c.oid = i.indexrelid
            join pg_namespace n on n.oid = c.relnamespace
            where n.nspname = :schema and i.indisvalid
            """
        ),
        {"schema": schema},
    )
    return {row.relname for row in rows}


def _index_columns(conn: Connection, schema: str, index: str) -> str:
    return conn.execute(
        text(
            """
            select pg_get_indexdef(c.oid) from pg_class c
            join pg_namespace n on n.oid = c.relnamespace
            where n.nspname = :schema and c.relname = :index
            """
        ),
        {"schema": schema, "index": index},
    ).scalar_one()


def _all_built(module) -> set[str]:
    return {module._NODES_AIRCON_INDEX, module._COMMANDS_ACK_INDEX, module._SENSOR_LATEST_INDEX}


def test_upgrade_reruns_after_the_second_index_failed(scratch) -> None:
    """첫 인덱스만 선 채 끊긴 상태에서 다시 upgrade 하면 나머지를 마저 건다."""
    engine, schema = scratch
    module = _migration_module()
    with engine.begin() as conn:
        conn.execute(text(f"CREATE INDEX {module._NODES_AIRCON_INDEX} ON {schema}.nodes (aircon_id)"))

    with engine.connect() as conn:
        _upgrade(conn, schema)

    with engine.connect() as conn:
        assert _valid_indexes(conn, schema) == _all_built(module)


def test_upgrade_builds_both_indexes_from_scratch(scratch) -> None:
    engine, schema = scratch
    module = _migration_module()

    with engine.connect() as conn:
        _upgrade(conn, schema)

    with engine.connect() as conn:
        assert _valid_indexes(conn, schema) == _all_built(module)


def test_upgrade_adds_id_to_the_sensor_latest_index_under_the_same_name(scratch) -> None:
    engine, schema = scratch
    module = _migration_module()

    with engine.connect() as conn:
        _upgrade(conn, schema)

    with engine.connect() as conn:
        assert "(node_id, measured_at DESC, id DESC)" in _index_columns(
            conn, schema, module._SENSOR_LATEST_INDEX
        )


def test_upgrade_reruns_after_the_sensor_rebuild_stopped_midway(scratch) -> None:
    """임시 인덱스만 선 채 끊긴 상태(옛 인덱스도 그대로)에서 다시 upgrade 하면 이름까지 바꿔 마친다."""
    engine, schema = scratch
    module = _migration_module()
    with engine.begin() as conn:
        conn.execute(
            text(
                f"CREATE INDEX {module._SENSOR_LATEST_BUILDING}"
                f" ON {schema}.sensor_readings (node_id, measured_at desc, id desc)"
            )
        )

    with engine.connect() as conn:
        _upgrade(conn, schema)

    with engine.connect() as conn:
        assert _valid_indexes(conn, schema) == _all_built(module)
        assert "id DESC" in _index_columns(conn, schema, module._SENSOR_LATEST_INDEX)
