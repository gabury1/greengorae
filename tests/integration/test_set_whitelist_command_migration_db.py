"""`20261105_0001` 이 화이트리스트 명령 종류 `SET_WHITELIST` 를 받는다 — 실 DB 통합 테스트.

화이트리스트도 `device_commands` 에 행으로 남고 같은 길로 나간다. 대상은 허브다.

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

HUB_MAC = "AA:33:00:00:01:15"
HUB_ID = UUID("019701ce-0000-7000-8000-000000110511")


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL, required_tables={"device_commands": "20261105_0001_set_whitelist_command"}
    )
    _cleanup(engine)
    with engine.begin() as conn:
        seed_devices(conn, (HUB_MAC, "HUB"))
        conn.execute(
            text(
                "insert into hubs (id, name, mac_address, firmware_version) "
                "values (:id, :mac, :mac, 'unknown')"
            ),
            {"id": str(HUB_ID), "mac": HUB_MAC},
        )
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("delete from device_commands where hub_id = :hub"), {"hub": str(HUB_ID)})
        conn.execute(text("delete from hubs where mac_address = :mac"), {"mac": HUB_MAC})
        purge_devices(conn, HUB_MAC)


def _migration_module():
    """마이그레이션 모듈을 경로로 불러온다 — 숫자로 시작해 `import` 문으로는 못 부른다."""
    path = Path(__file__).resolve().parents[2] / "migrations" / "versions"
    path = path / "20261105_0001_set_whitelist_command.py"
    spec = importlib.util.spec_from_file_location("migration_20261105_0001", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _insert(conn, command_type: str, *, hub: bool):
    return conn.execute(
        text(
            """
            insert into device_commands (id, hub_id, command_type, payload, source)
            values (gen_random_uuid(), :hub_id, :type, '{}'::jsonb, 'SYSTEM')
            returning id
            """
        ),
        {"hub_id": str(HUB_ID) if hub else None, "type": command_type},
    ).scalar_one()


def test_a_whitelist_command_is_accepted_with_its_hub(engine) -> None:
    with engine.begin() as conn:
        _insert(conn, "SET_WHITELIST", hub=True)


def test_a_whitelist_command_needs_its_hub(engine) -> None:
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert(conn, "SET_WHITELIST", hub=False)


def test_the_other_hub_commands_still_need_their_hub(engine) -> None:
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert(conn, "HUB_RESTART", hub=False)


def test_down_removes_the_whitelist_rows_and_up_accepts_them_again(engine) -> None:
    """downgrade → upgrade 를 트랜잭션 하나 안에서 재생하고 끝에 롤백한다.

    CLI 로 돌리면 함께 쓰는 통합 DB 스키마가 전역으로 바뀐다
    (`test_command_numbers_migration_db.py` 와 같은 까닭).
    """
    module = _migration_module()
    with engine.connect() as conn:
        transaction = conn.begin()
        try:
            _insert(conn, "SET_WHITELIST", hub=True)
            kept = _insert(conn, "HUB_RESTART", hub=True)
            with Operations.context(MigrationContext.configure(conn)):
                module.downgrade()
                down = (
                    conn.execute(
                        text("select id from device_commands where hub_id = :hub"), {"hub": str(HUB_ID)}
                    )
                    .scalars()
                    .all()
                )
                with pytest.raises(IntegrityError):
                    with conn.begin_nested():
                        _insert(conn, "SET_WHITELIST", hub=True)
                module.upgrade()
            _insert(conn, "SET_WHITELIST", hub=True)
        finally:
            transaction.rollback()

    assert down == [kept]
