"""`DeviceCommandRepository.find_many` · `mark_sent_many` — 자동 명령 묶음을 한 번에 읽고 한 번에 SENT 로. 실 DB.

`mark_sent_many` 는 PENDING 만 바꾼다. 그 사이 ACK 가 먼저 와 ACKED 가 된 행은 그대로 둔다.
로컬 Postgres 가 없으면 skip.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.repositories.postgres_device_command_repository import (
    PostgresDeviceCommandRepository,
)
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums import CommandSource, CommandStatus, CommandType
from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

HUB_MAC = "9E:1F:00:00:0C:01"
HUB_ID = UUID("019701ce-0000-7000-8000-000000000c01")
NOW = datetime(2026, 11, 6, 3, 5, tzinfo=timezone.utc)


@pytest.fixture()
def repository():
    engine = make_integration_engine(
        DB_URL, required_tables={"device_commands": "20261105_0001_set_whitelist_command"}
    )
    _cleanup(engine)
    with engine.begin() as conn:
        seed_devices(conn, (HUB_MAC, "HUB"))
        conn.execute(
            text(
                "insert into hubs (id, name, mac_address, firmware_version) values (:id, :mac, :mac, 'unknown')"
            ),
            {"id": str(HUB_ID), "mac": HUB_MAC},
        )
    yield PostgresDeviceCommandRepository(sessionmaker(engine))
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("delete from device_commands where hub_id = :hub"), {"hub": str(HUB_ID)})
        conn.execute(text("delete from hubs where id = :hub"), {"hub": str(HUB_ID)})
        purge_devices(conn, HUB_MAC)


def _put(repository, cmd_id: int) -> DeviceCommand:
    return repository.create(
        DeviceCommand.issue(
            command_type=CommandType.HUB_STATUS,
            payload={},
            source=CommandSource.SYSTEM,
            now=NOW,
            hub_id=HUB_ID,
            cmd_id=cmd_id,
        )
    )


def test_find_many_reads_the_bundle_and_drops_unknown_ids(repository) -> None:
    rows = [_put(repository, i) for i in (1, 2, 3)]

    found = repository.find_many([rows[0].id, rows[2].id, uuid4()])

    assert sorted(c.id for c in found) == sorted([rows[0].id, rows[2].id])
    assert repository.find_many([]) == []


def test_mark_sent_many_changes_only_pending_rows(repository) -> None:
    pending, acked_first, other = (_put(repository, i) for i in (1, 2, 3))
    repository.update(acked_first.id, lambda c: c.mark_acked(now=NOW))

    changed = repository.mark_sent_many([pending.id, acked_first.id], now=NOW)

    assert changed == 1
    assert (repository.find(pending.id).status, repository.find(pending.id).sent_at) == (
        CommandStatus.SENT,
        NOW,
    )
    assert repository.find(acked_first.id).status is CommandStatus.ACKED
    assert repository.find(other.id).status is CommandStatus.PENDING
    assert repository.mark_sent_many([], now=NOW) == 0
