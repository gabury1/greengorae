"""`sensor_readings` 중복 막기 — 실 Postgres.

같은 (노드, 측정 시각)이 두 번 와도 한 행만 남는다. 큐가 같은 통을 다시 줄 때 저장 워커가
그대로 다시 넣어도 되는 근거다(판 문서 `2단계 — 저장 워커` ④ · W2). 마이그레이션은
`test_lookup_indexes_migration_db.py` 처럼 버리는 스키마에서 돌린다 — 공유 DB 의 `public`
인덱스를 지웠다 세우면 형제 통합 테스트가 거짓 실패한다.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.repositories.postgres_hub_repository import PostgresHubRepository
from app.core.adapters.outbound.persistence.repositories.postgres_node_repository import (
    PostgresNodeRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_telemetry_repository import (
    PostgresTelemetryRepository,
)
from app.core.domain.models import SensorReading
from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

NOW = datetime(2026, 10, 30, 10, 0, tzinfo=UTC)
HUB_MAC = "9E:1F:00:00:07:01"
NODE_MAC = "9E:1F:00:00:07:11"
UNIQUE_INDEX = "uq_sensor_readings_node_measured_at"


@pytest.fixture()
def engine():
    engine = make_integration_engine(DB_URL, required_tables={"sensor_readings": "", "devices": ""})
    _cleanup(engine)
    with engine.begin() as conn:
        seed_devices(conn, (HUB_MAC, "HUB"), (NODE_MAC, "SENSOR_NODE"))
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "delete from sensor_readings where node_id in (select id from nodes where mac_address = :mac)"
            ),
            {"mac": NODE_MAC},
        )
        conn.execute(text("delete from nodes where mac_address = :mac"), {"mac": NODE_MAC})
        conn.execute(text("delete from hubs where mac_address = :mac"), {"mac": HUB_MAC})
        purge_devices(conn, HUB_MAC, NODE_MAC)


def _node_id(engine):
    hub_repository = PostgresHubRepository(sessionmaker(engine))
    node_repository = PostgresNodeRepository(sessionmaker(engine))
    hub = hub_repository.announce_many([Hub.provision(mac_address=HUB_MAC, now=NOW)])[HUB_MAC]
    node = Node.provision(hub_id=hub.id, mac_address=NODE_MAC, node_type=NodeType.SENSOR_NODE, now=NOW)
    return node_repository.announce_many([node])[NODE_MAC].id


def _reading(node_id, measured_at: datetime, temperature: float = 24.0) -> SensorReading:
    return SensorReading.record(
        node_id=node_id, temperature=temperature, humidity=40.0, measured_at=measured_at, now=NOW
    )


def _stored(engine, node_id) -> int:
    with engine.connect() as conn:
        return conn.execute(
            text("select count(*) from sensor_readings where node_id = :id"), {"id": str(node_id)}
        ).scalar_one()


def test_the_same_report_stored_twice_leaves_one_row(engine):
    node_id = _node_id(engine)
    telemetry = PostgresTelemetryRepository(engine)

    first = telemetry.create_many([_reading(node_id, NOW)])
    # 큐가 같은 통을 다시 준 경우 — 새 id 로 만들어도 (노드, 시각)이 같다
    second = telemetry.create_many([_reading(node_id, NOW)])

    assert (first, second) == (1, 0)
    assert _stored(engine, node_id) == 1


def test_a_batch_that_repeats_a_report_inside_itself_stores_it_once(engine):
    node_id = _node_id(engine)
    telemetry = PostgresTelemetryRepository(engine)
    later = NOW + timedelta(minutes=5)

    inserted = telemetry.create_many(
        [_reading(node_id, NOW), _reading(node_id, NOW), _reading(node_id, later)]
    )

    assert inserted == 2
    assert _stored(engine, node_id) == 2


# ── 마이그레이션 ────────────────────────────────────────────────────────────


def _migration_module():
    """`20261030_0001` 모듈을 경로로 불러온다 — 숫자로 시작해 `import` 문으로는 못 부른다."""
    path = (
        Path(__file__).resolve().parents[2]
        / "migrations"
        / "versions"
        / "20261030_0001_sensor_readings_dedupe_key.py"
    )
    spec = importlib.util.spec_from_file_location("migration_20261030_0001", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def scratch() -> Iterator[tuple[Engine, str]]:
    engine = make_integration_engine(DB_URL)
    schema = f"dedupe_idx_{uuid4().hex[:12]}"
    with engine.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
        conn.execute(
            text(f"CREATE TABLE {schema}.sensor_readings (id uuid, node_id uuid, measured_at timestamptz)")
        )
    try:
        yield engine, schema
    finally:
        with engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        engine.dispose()


def _run(conn: Connection, schema: str, step: str) -> None:
    conn.execute(text(f"SET search_path TO {schema}"))
    conn.commit()
    with Operations.context(MigrationContext.configure(conn)):
        getattr(_migration_module(), step)()


def _index_definition(conn: Connection, schema: str) -> str | None:
    return conn.execute(
        text(
            """
            select pg_get_indexdef(c.oid) from pg_class c
            join pg_namespace n on n.oid = c.relnamespace
            join pg_index i on i.indexrelid = c.oid
            where n.nspname = :schema and c.relname = :index and i.indisvalid
            """
        ),
        {"schema": schema, "index": UNIQUE_INDEX},
    ).scalar_one_or_none()


def test_upgrade_builds_the_unique_key_and_downgrade_removes_it(scratch) -> None:
    engine, schema = scratch

    with engine.connect() as conn:
        _run(conn, schema, "upgrade")
        built = _index_definition(conn, schema)
        # 끊긴 뒤 다시 돌아도 「이미 있다」로 멈추지 않는다
        _run(conn, schema, "upgrade")
        _run(conn, schema, "downgrade")
        removed = _index_definition(conn, schema)

    assert built is not None
    assert "UNIQUE" in built
    assert "(node_id, measured_at)" in built
    assert removed is None


def test_a_build_that_failed_on_duplicates_fails_again_until_they_are_cleaned(scratch) -> None:
    """겹친 행 때문에 빌드가 실패하면 INVALID 인덱스가 남는다.

    서버는 재시작하며 마이그레이션을 다시 돈다. 그때 남은 INVALID 인덱스를 「이미 있다」로 넘기면
    리비전만 오르고, 저장소의 ON CONFLICT 가 기댈 인덱스가 없다. 겹친 행이 남아 있는 동안은
    다시 돌아도 실패해야 하고, 정리한 뒤에는 제대로 지어져야 한다.
    """
    engine, schema = scratch
    node_id = uuid4()
    with engine.begin() as conn:
        for _ in range(2):
            conn.execute(
                text(f"insert into {schema}.sensor_readings values (:id, :node_id, :measured_at)"),
                {"id": uuid4(), "node_id": node_id, "measured_at": NOW},
            )

    for _ in range(2):
        with engine.connect() as conn, pytest.raises(IntegrityError):
            _run(conn, schema, "upgrade")

    with engine.begin() as conn:
        conn.execute(text(f"delete from {schema}.sensor_readings"))
    with engine.connect() as conn:
        _run(conn, schema, "upgrade")
        built = _index_definition(conn, schema)

    assert built is not None
