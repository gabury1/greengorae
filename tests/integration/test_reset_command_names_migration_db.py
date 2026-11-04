"""`20261104_0001` 이 리셋 두 명령의 이름을 펌웨어 이름으로 바꾼다 — 실 DB 통합 테스트.

노드 리셋 `RESET_NODE` → `NODE_RESET`, 허브 재시작 `RESET_HUB` → `HUB_RESTART`. 펌웨어가 받는
이름이 곧 저장 이름이 된다.

로컬 Postgres 가 없으면 skip. 가드 계약은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from uuid import UUID

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

HUB_MAC = "AA:33:00:00:01:13"
HUB_ID = UUID("019701ce-0000-7000-8000-000000110311")
NODE_MAC = "AA:33:00:00:01:14"
NODE_ID = UUID("019701ce-0000-7000-8000-000000110312")


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL, required_tables={"device_commands": "20261104_0001_reset_command_names"}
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
    """마이그레이션 모듈을 경로로 불러온다 — 숫자로 시작해 `import` 문으로는 못 부른다."""
    path = Path(__file__).resolve().parents[2] / "migrations" / "versions"
    path = path / "20261104_0001_reset_command_names.py"
    spec = importlib.util.spec_from_file_location("migration_20261104_0001", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _insert(conn, command_type: str, *, hub: bool):
    target = {"hub_id": str(HUB_ID), "node_id": None} if hub else {"hub_id": None, "node_id": str(NODE_ID)}
    return conn.execute(
        text(
            """
            insert into device_commands (id, hub_id, node_id, command_type, payload, source)
            values (gen_random_uuid(), :hub_id, :node_id, :type, '{}'::jsonb, 'SYSTEM')
            returning id
            """
        ),
        {**target, "type": command_type},
    ).scalar_one()


def _types(conn) -> dict[UUID, str]:
    return dict(
        conn.execute(
            text("select id, command_type from device_commands where hub_id = :hub or node_id = :node"),
            {"hub": str(HUB_ID), "node": str(NODE_ID)},
        ).all()
    )


def test_the_firmware_names_are_accepted_with_their_targets(engine) -> None:
    with engine.begin() as conn:
        _insert(conn, "NODE_RESET", hub=False)
        _insert(conn, "HUB_RESTART", hub=True)


@pytest.mark.parametrize(("command_type", "hub"), [("RESET_NODE", False), ("RESET_HUB", True)])
def test_the_old_names_are_rejected(engine, command_type: str, hub: bool) -> None:
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert(conn, command_type, hub=hub)


@pytest.mark.parametrize(("command_type", "hub"), [("NODE_RESET", True), ("HUB_RESTART", False)])
def test_the_new_names_need_their_target(engine, command_type: str, hub: bool) -> None:
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert(conn, command_type, hub=hub)


def test_down_and_up_rename_the_stored_rows_both_ways(engine) -> None:
    """downgrade → upgrade 를 트랜잭션 하나 안에서 재생하고 끝에 롤백한다.

    CLI 로 돌리면 함께 쓰는 통합 DB 스키마가 전역으로 바뀐다
    (`test_command_numbers_migration_db.py` 와 같은 까닭).
    """
    module = _migration_module()
    with engine.connect() as conn:
        transaction = conn.begin()
        try:
            node_row = _insert(conn, "NODE_RESET", hub=False)
            hub_row = _insert(conn, "HUB_RESTART", hub=True)
            with Operations.context(MigrationContext.configure(conn)):
                module.downgrade()
                down = _types(conn)
                module.upgrade()
            up = _types(conn)
        finally:
            transaction.rollback()

    assert down == {node_row: "RESET_NODE", hub_row: "RESET_HUB"}
    assert up == {node_row: "NODE_RESET", hub_row: "HUB_RESTART"}
