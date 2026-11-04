"""`20261103_0001` 이 `device_commands` 에 연 칸 · 제약 — 실 DB 통합 테스트.

명령 장부를 `device_commands` 하나로 합치기 전에 자리부터 넓힌다(제어 워커 문서 ①).
여기서 재는 것은 마이그레이션 DDL 자체다 — 칸을 채우는 코드는 아직 없다.

로컬 Postgres 가 없으면 skip. 가드 계약은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from uuid import UUID

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

HUB_MAC = "AA:33:00:00:01:03"
HUB_ID = UUID("019701ce-0000-7000-8000-000000110301")
NODE_MAC = "AA:33:00:00:01:04"
NODE_ID = UUID("019701ce-0000-7000-8000-000000110302")


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL, required_tables={"device_commands": "20261103_0001_command_numbers"}
    )
    _cleanup(engine)
    with engine.begin() as conn:
        seed_devices(conn, (HUB_MAC, "HUB"), (NODE_MAC, "SENSOR_NODE"))
        conn.execute(
            text(
                "insert into hubs (id, name, mac_address, firmware_version) "
                "values (:id, :mac, :mac, 'unknown')"
            ),
            {"id": str(HUB_ID), "mac": HUB_MAC},
        )
        conn.execute(
            text(
                "insert into nodes (id, hub_id, mac_address, node_type, firmware_version) "
                "values (:id, :hub, :mac, 'SENSOR_NODE', 'unknown')"
            ),
            {"id": str(NODE_ID), "hub": str(HUB_ID), "mac": NODE_MAC},
        )
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("delete from device_commands where hub_id = :hub or node_id = :node"),
            {"hub": str(HUB_ID), "node": str(NODE_ID)},
        )
        conn.execute(text("delete from nodes where mac_address = :mac"), {"mac": NODE_MAC})
        conn.execute(text("delete from hubs where mac_address = :mac"), {"mac": HUB_MAC})
        purge_devices(conn, NODE_MAC, HUB_MAC)


def _migration_module():
    """`20261103_0001` 모듈을 경로로 불러온다 — 숫자로 시작해 `import` 문으로는 못 부른다.

    이름을 이 파일에 베껴 적지 않는다 — 베끼면 마이그레이션이 이름을 바꿔도 이 테스트가
    옛 이름을 쥔 채 계속 초록이다.
    """
    path = Path(__file__).resolve().parents[2] / "migrations" / "versions"
    path = path / "20261103_0001_command_numbers.py"
    spec = importlib.util.spec_from_file_location("migration_20261103_0001", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _insert_command(conn, *, command_type: str, payload: dict, hub: bool, cmd_id: int | None = None):
    target = {"hub_id": str(HUB_ID), "node_id": None} if hub else {"hub_id": None, "node_id": str(NODE_ID)}
    return conn.execute(
        text(
            """
            insert into device_commands (id, hub_id, node_id, command_type, payload, source, cmd_id)
            values (gen_random_uuid(), :hub_id, :node_id, :type, cast(:payload as jsonb), 'SYSTEM', :cmd_id)
            returning id
            """
        ),
        {**target, "type": command_type, "payload": json.dumps(payload), "cmd_id": cmd_id},
    ).scalar_one()


def _columns(conn) -> set[str]:
    return {
        row.column_name
        for row in conn.execute(
            text(
                "select column_name from information_schema.columns "
                "where table_schema = 'public' and table_name = 'device_commands'"
            )
        )
    }


def _primary_key(conn) -> list[str]:
    return list(
        conn.execute(
            text(
                """
                select a.attname
                from pg_index i
                join pg_attribute a on a.attrelid = i.indrelid and a.attnum = any(i.indkey)
                where i.indrelid = 'device_commands'::regclass and i.indisprimary
                order by array_position(i.indkey, a.attnum)
                """
            )
        ).scalars()
    )


def test_new_columns_and_primary_key(engine) -> None:
    module = _migration_module()
    with engine.connect() as conn:
        assert {module._CMD_ID, module._TICK_AT, module._STORE_ID} <= _columns(conn)
        # 하이퍼테이블은 유니크 키에 시간 칸이 있어야 한다(제어 워커 W27).
        assert _primary_key(conn) == ["id", "created_at"]


def test_up_down_up_round_trip_restores_the_same_shape(engine) -> None:
    """downgrade → upgrade 를 트랜잭션 하나 안에서 재생하고 끝에 롤백한다.

    CLI 로 돌리면 함께 쓰는 통합 DB 스키마가 전역으로 바뀐다
    (`test_hub_whitelist_revision_migration_db.py` 와 같은 까닭).
    """
    module = _migration_module()
    with engine.connect() as conn:
        transaction = conn.begin()
        try:
            before = (_columns(conn), _primary_key(conn))
            with Operations.context(MigrationContext.configure(conn)):
                module.downgrade()
                down = (_columns(conn), _primary_key(conn))
                module.upgrade()
            after = (_columns(conn), _primary_key(conn))
        finally:
            transaction.rollback()

    assert module._CMD_ID not in down[0] and down[1] == ["id"]
    assert after == before


def test_backfill_copies_the_number_from_payload(engine) -> None:
    module = _migration_module()
    with engine.begin() as conn:
        numbered = _insert_command(conn, command_type="HUB_STATUS", payload={"mqtt_cmd_id": 7}, hub=True)
        bare = _insert_command(conn, command_type="HUB_STATUS", payload={}, hub=True)
        broken = _insert_command(conn, command_type="HUB_STATUS", payload={"mqtt_cmd_id": "x"}, hub=True)
        outside = _insert_command(conn, command_type="HUB_STATUS", payload={"mqtt_cmd_id": 70000}, hub=True)
        conn.execute(text(module.BACKFILL_SQL))
        stored = dict(
            conn.execute(
                text("select id, cmd_id from device_commands where hub_id = :hub"), {"hub": str(HUB_ID)}
            ).all()
        )

    assert stored == {numbered: 7, bare: None, broken: None, outside: None}


@pytest.mark.parametrize("bad", [0, 65536, -1])
def test_cmd_id_outside_the_cycle_is_rejected(engine, bad: int) -> None:
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert_command(conn, command_type="HUB_STATUS", payload={}, hub=True, cmd_id=bad)


@pytest.mark.parametrize("edge", [1, 65535])
def test_cmd_id_at_the_edges_is_kept(engine, edge: int) -> None:
    with engine.begin() as conn:
        command_id = _insert_command(conn, command_type="HUB_STATUS", payload={}, hub=True, cmd_id=edge)
    with engine.connect() as conn:
        stored = conn.execute(
            text("select cmd_id from device_commands where id = :id"), {"id": command_id}
        ).scalar_one()
    assert stored == edge


def test_the_two_settings_types_are_accepted_with_their_targets(engine) -> None:
    with engine.begin() as conn:
        _insert_command(conn, command_type="SET_PROTOCOL", payload={}, hub=False)
        _insert_command(conn, command_type="HUB_RESTART", payload={}, hub=True)


@pytest.mark.parametrize(("command_type", "hub"), [("SET_PROTOCOL", True), ("HUB_RESTART", False)])
def test_the_two_settings_types_need_their_target(engine, command_type: str, hub: bool) -> None:
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert_command(conn, command_type=command_type, payload={}, hub=hub)


def test_hub_number_index_exists(engine) -> None:
    with engine.connect() as conn:
        found = conn.execute(
            text(
                "select indisvalid from pg_index where indexrelid = to_regclass('ix_device_commands_hub_cmd_id')"
            )
        ).scalar_one_or_none()
    assert found is True
