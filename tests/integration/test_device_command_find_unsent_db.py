"""`DeviceCommandRepository.find_unsent` — 와치독이 기록만 되고 안 나간 명령을 고른다. 실 DB.

창은 `created_after` 를 담고 `created_before` 를 뺀다. PENDING 이 아니거나 자동 명령이면 창 안이어도
담지 않는다. 행은 저장소로 만든 뒤 `created_at` · `status` 만 SQL 로 옮겨 심는다.
로컬 Postgres 가 없으면 skip. 가드 계약은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.repositories.postgres_device_command_repository import (
    PostgresDeviceCommandRepository,
)
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums import CommandSource, CommandStatus, CommandType
from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

STORE_ID = UUID("019700ff-0000-7000-8000-0000000004a1")
HUB_ID = UUID("019700ff-0000-7000-8000-0000000004b1")
IR_NODE_ID = UUID("019700ff-0000-7000-8000-0000000004c1")
AIRCON_ID = UUID("019700ff-0000-7000-8000-0000000004e1")
HUB_MAC = f"C1:{str(HUB_ID)[-8:]}"
IR_NODE_MAC = f"C1:{str(IR_NODE_ID)[-8:]}"
AT = datetime(2026, 11, 7, 3, 4, tzinfo=timezone.utc)
AFTER = AT - timedelta(seconds=600)
BEFORE = AT - timedelta(seconds=60)


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL, required_tables={"device_commands": "20261107_0001_pending_commands_index"}
    )
    _cleanup(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                "insert into stores (id, name, address, region, store_type, status) "
                "values (:id, '다시 넣기 매장', '주소', '지역', 'CAFE', 'ACTIVE')"
            ),
            {"id": str(STORE_ID)},
        )
        seed_devices(conn, (HUB_MAC, "HUB"), (IR_NODE_MAC, "IR_NODE"))
        conn.execute(
            text(
                "insert into hubs (id, store_id, name, mac_address, firmware_version, status) "
                "values (:id, :store, '허브', :mac, '1.0.0', 'ONLINE')"
            ),
            {"id": str(HUB_ID), "store": str(STORE_ID), "mac": HUB_MAC},
        )
        conn.execute(
            text(
                "insert into aircons (id, store_id, name, brand, protocol, rated_kw, status) "
                "values (:id, :store, '홀', 'WINIA', 'TCL112AC', 2.5, 'ACTIVE')"
            ),
            {"id": str(AIRCON_ID), "store": str(STORE_ID)},
        )
        conn.execute(
            text(
                "insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status) "
                "values (:id, :aircon, :hub, :mac, 'IR_NODE', '1.0.0', 'ONLINE')"
            ),
            {"id": str(IR_NODE_ID), "aircon": str(AIRCON_ID), "hub": str(HUB_ID), "mac": IR_NODE_MAC},
        )
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("delete from device_commands where hub_id = :hub"), {"hub": str(HUB_ID)})
        conn.execute(text("delete from nodes where id = :id"), {"id": str(IR_NODE_ID)})
        conn.execute(text("delete from aircons where id = :id"), {"id": str(AIRCON_ID)})
        conn.execute(text("delete from hubs where id = :id"), {"id": str(HUB_ID)})
        purge_devices(conn, HUB_MAC, IR_NODE_MAC)
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})


def _plant(
    engine,
    *,
    created_at: datetime,
    status: CommandStatus = CommandStatus.PENDING,
    source: CommandSource = CommandSource.SYSTEM,
    command_type: CommandType = CommandType.IR_SEND,
) -> UUID:
    """명령 한 행을 저장소로 만들고, `created_at` · `status` 를 원하는 값으로 옮긴다."""
    on_aircon = command_type is CommandType.IR_SEND
    command = DeviceCommand.issue(
        command_type=command_type,
        payload={"power": True} if on_aircon else {"revision": 1},
        source=source,
        now=AT,
        aircon_id=AIRCON_ID if on_aircon else None,
        node_id=IR_NODE_ID if on_aircon else None,
        hub_id=HUB_ID,
        store_id=STORE_ID,
        cmd_id=1,
        tick_at=AT if source is CommandSource.AUTO else None,
    )
    PostgresDeviceCommandRepository(sessionmaker(engine)).create(command)
    with engine.begin() as conn:
        conn.execute(
            text(
                "update device_commands set created_at = :created_at, status = :status, "
                "sent_at = case when :status = 'PENDING' then null else :created_at end, "
                "acked_at = case when :status = 'ACKED' then :created_at end "
                "where id = :id"
            ),
            {"id": str(command.id), "created_at": created_at, "status": status.value},
        )
    return command.id


def _found(engine) -> set[UUID]:
    repo = PostgresDeviceCommandRepository(sessionmaker(engine))
    return {command.id for command in repo.find_unsent(created_after=AFTER, created_before=BEFORE)}


def test_a_pending_command_inside_the_window_is_found(engine) -> None:
    inside = _plant(engine, created_at=AT - timedelta(seconds=90))
    whitelist = _plant(engine, created_at=AT - timedelta(seconds=90), command_type=CommandType.SET_WHITELIST)

    assert _found(engine) == {inside, whitelist}


def test_the_window_holds_its_start_and_drops_its_end(engine) -> None:
    start = _plant(engine, created_at=AFTER)
    _plant(engine, created_at=BEFORE)

    assert _found(engine) == {start}


def test_commands_outside_the_window_are_not_found(engine) -> None:
    _plant(engine, created_at=AFTER - timedelta(seconds=1))
    _plant(engine, created_at=AT - timedelta(seconds=30))

    assert _found(engine) == set()


@pytest.mark.parametrize("status", [CommandStatus.SENT, CommandStatus.ACKED, CommandStatus.FAILED])
def test_a_command_that_left_pending_is_not_found(engine, status: CommandStatus) -> None:
    _plant(engine, created_at=AT - timedelta(seconds=90), status=status)

    assert _found(engine) == set()


def test_an_auto_command_is_not_found(engine) -> None:
    # 자동 명령의 PENDING 은 그 묶음 메시지가 다시 와서 보낸다.
    _plant(engine, created_at=AT - timedelta(seconds=90), source=CommandSource.AUTO)

    assert _found(engine) == set()
