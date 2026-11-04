"""`DeviceCommandRepository.has_newer` — 같은 대상 · 같은 종류에 더 나중에 만든 명령이 있나. 실 DB.

제어 워커가 보내기 직전에 묻는다. 있으면 큐에서 순서가 바뀌어 늦게 온 옛 명령이라 보내지 않는다.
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
from app.core.domain.models.device.enums import CommandSource, CommandType
from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

HUB_MAC = "9E:1F:00:00:08:01"
NODE_MAC = "9E:1F:00:00:08:02"
OTHER_NODE_MAC = "9E:1F:00:00:08:03"
HUB_ID = UUID("019701ce-0000-7000-8000-000000000801")
NODE_ID = UUID("019701ce-0000-7000-8000-000000000802")
OTHER_NODE_ID = UUID("019701ce-0000-7000-8000-000000000803")
T0 = datetime(2026, 11, 4, 3, 0, tzinfo=timezone.utc)


@pytest.fixture()
def repo():
    engine = make_integration_engine(
        DB_URL, required_tables={"device_commands": "20261103_0001_command_numbers"}
    )
    _cleanup(engine)
    with engine.begin() as conn:
        seed_devices(conn, (HUB_MAC, "HUB"), (NODE_MAC, "SENSOR_NODE"), (OTHER_NODE_MAC, "SENSOR_NODE"))
        conn.execute(
            text(
                "insert into hubs (id, name, mac_address, firmware_version) values (:id, :mac, :mac, 'unknown')"
            ),
            {"id": str(HUB_ID), "mac": HUB_MAC},
        )
        for node_id, mac in ((NODE_ID, NODE_MAC), (OTHER_NODE_ID, OTHER_NODE_MAC)):
            conn.execute(
                text(
                    "insert into nodes (id, hub_id, mac_address, node_type, firmware_version) "
                    "values (:id, :hub, :mac, 'SENSOR_NODE', 'unknown')"
                ),
                {"id": str(node_id), "hub": str(HUB_ID), "mac": mac},
            )
    yield engine, PostgresDeviceCommandRepository(sessionmaker(engine))
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("delete from device_commands where hub_id = :hub"), {"hub": str(HUB_ID)})
        conn.execute(text("delete from nodes where hub_id = :hub"), {"hub": str(HUB_ID)})
        conn.execute(text("delete from hubs where id = :hub"), {"hub": str(HUB_ID)})
        purge_devices(conn, NODE_MAC, OTHER_NODE_MAC, HUB_MAC)


def _put(repo_pair, command_type: CommandType, *, node_id: UUID, at: datetime) -> DeviceCommand:
    engine, repository = repo_pair
    command = repository.create(
        DeviceCommand.issue(
            command_type=command_type,
            payload={},
            source=CommandSource.SYSTEM,
            now=at,
            node_id=node_id,
            hub_id=HUB_ID,
            cmd_id=1,
        )
    )
    # 만든 시각은 DB 시계가 정한다. 순서를 재려고 테스트가 시각을 맞춰 둔다.
    with engine.begin() as conn:
        conn.execute(
            text("update device_commands set created_at = :at where id = :id"), {"at": at, "id": command.id}
        )
    return repository.find(command.id)


def test_a_newer_command_of_the_same_kind_to_the_same_target_counts(repo) -> None:
    older = _put(repo, CommandType.SET_INTERVAL, node_id=NODE_ID, at=T0)
    newer = _put(repo, CommandType.SET_INTERVAL, node_id=NODE_ID, at=T0 + timedelta(seconds=1))

    assert repo[1].has_newer(older) is True
    assert repo[1].has_newer(newer) is False


def test_another_kind_or_another_target_does_not_count(repo) -> None:
    older = _put(repo, CommandType.SET_INTERVAL, node_id=NODE_ID, at=T0)
    _put(repo, CommandType.TEST, node_id=NODE_ID, at=T0 + timedelta(seconds=1))
    _put(repo, CommandType.SET_INTERVAL, node_id=OTHER_NODE_ID, at=T0 + timedelta(seconds=1))

    assert repo[1].has_newer(older) is False


def test_the_same_instant_is_ordered_by_id(repo) -> None:
    first = _put(repo, CommandType.SET_INTERVAL, node_id=NODE_ID, at=T0)
    second = _put(repo, CommandType.SET_INTERVAL, node_id=NODE_ID, at=T0)
    earlier, later = sorted((first, second), key=lambda command: command.id)

    assert repo[1].has_newer(earlier) is True
    assert repo[1].has_newer(later) is False
