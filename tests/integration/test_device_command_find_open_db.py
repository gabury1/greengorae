"""`DeviceCommandRepository.find_open` — 한 허브 · 한 종류의 아직 안 끝난 명령(PENDING · SENT). 실 DB.

화이트리스트에는 ACK 가 없어, 허브가 상태 보고에 확정 revision 을 실어 오면 그 허브의 열린
`SET_WHITELIST` 행을 이것으로 읽어 끝낸다. 로컬 Postgres 가 없으면 skip.
"""

from __future__ import annotations

from datetime import datetime, timezone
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

HUB_MAC = "9E:1F:00:00:09:01"
OTHER_HUB_MAC = "9E:1F:00:00:09:02"
HUB_ID = UUID("019701ce-0000-7000-8000-000000000901")
OTHER_HUB_ID = UUID("019701ce-0000-7000-8000-000000000902")
NOW = datetime(2026, 11, 6, 3, 0, tzinfo=timezone.utc)


@pytest.fixture()
def repository():
    engine = make_integration_engine(
        DB_URL, required_tables={"device_commands": "20261105_0001_set_whitelist_command"}
    )
    _cleanup(engine)
    with engine.begin() as conn:
        seed_devices(conn, (HUB_MAC, "HUB"), (OTHER_HUB_MAC, "HUB"))
        for hub_id, mac in ((HUB_ID, HUB_MAC), (OTHER_HUB_ID, OTHER_HUB_MAC)):
            conn.execute(
                text(
                    "insert into hubs (id, name, mac_address, firmware_version) "
                    "values (:id, :mac, :mac, 'unknown')"
                ),
                {"id": str(hub_id), "mac": mac},
            )
    yield PostgresDeviceCommandRepository(sessionmaker(engine))
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        for hub_id in (HUB_ID, OTHER_HUB_ID):
            conn.execute(text("delete from device_commands where hub_id = :hub"), {"hub": str(hub_id)})
            conn.execute(text("delete from hubs where id = :hub"), {"hub": str(hub_id)})
        purge_devices(conn, HUB_MAC, OTHER_HUB_MAC)


def _put(repository, command_type: CommandType, *, hub_id: UUID = HUB_ID, cmd_id: int, settle=None):
    payload = {"revision": cmd_id, "addresses": []} if command_type is CommandType.SET_WHITELIST else {}
    command = repository.create(
        DeviceCommand.issue(
            command_type=command_type,
            payload=payload,
            source=CommandSource.SYSTEM,
            now=NOW,
            hub_id=hub_id,
            cmd_id=cmd_id,
        )
    )
    if settle is not None:
        repository.update(command.id, settle)
    return command


def test_only_the_open_rows_of_that_hub_and_kind_come_back(repository) -> None:
    pending = _put(repository, CommandType.SET_WHITELIST, cmd_id=1)
    sent = _put(repository, CommandType.SET_WHITELIST, cmd_id=2, settle=lambda c: c.mark_sent(now=NOW))
    _put(repository, CommandType.SET_WHITELIST, cmd_id=3, settle=lambda c: c.mark_acked(now=NOW))
    _put(repository, CommandType.SET_WHITELIST, cmd_id=4, settle=lambda c: c.fail("x", now=NOW))
    _put(repository, CommandType.HUB_RESTART, cmd_id=5)
    _put(repository, CommandType.SET_WHITELIST, hub_id=OTHER_HUB_ID, cmd_id=6)

    found = repository.find_open(hub_id=HUB_ID, command_type=CommandType.SET_WHITELIST)

    assert sorted((c.id, c.status) for c in found) == sorted(
        [(pending.id, CommandStatus.PENDING), (sent.id, CommandStatus.SENT)]
    )
    assert all(isinstance(c, DeviceCommand) for c in found)


def test_nothing_open_gives_an_empty_list(repository) -> None:
    assert repository.find_open(hub_id=HUB_ID, command_type=CommandType.SET_WHITELIST) == []
