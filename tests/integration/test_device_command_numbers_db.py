"""명령 번호를 칸으로 쓰는 저장소 슬롯 셋 — 실 DB.

- `latest_cmd_ids`: 허브마다 가장 최근 행의 번호(번호가 돌아 MAX 가 아니다). 캐시 카운터 시드용
- `find_latest(cmd_id=)`: ACK 가 실어 온 번호로 그 허브의 가장 최근 명령
- `find_all(store_id=ANY_STORE, hub_id=)`: 허브 명령 로그. 에어컨 없는 설정 명령도 담는다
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
from app.core.ports.repositories.store_scope import ANY_STORE
from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

HUB_MAC = "9E:1F:00:00:0B:01"
OTHER_HUB_MAC = "9E:1F:00:00:0B:02"
HUB_ID = UUID("019701ce-0000-7000-8000-000000000b01")
OTHER_HUB_ID = UUID("019701ce-0000-7000-8000-000000000b02")
T0 = datetime(2026, 11, 4, 3, 0, tzinfo=timezone.utc)


@pytest.fixture()
def repo():
    engine = make_integration_engine(
        DB_URL, required_tables={"device_commands": "20261103_0001_command_numbers"}
    )
    _cleanup(engine)
    with engine.begin() as conn:
        seed_devices(conn, (HUB_MAC, "HUB"), (OTHER_HUB_MAC, "HUB"))
        for hub_id, mac in ((HUB_ID, HUB_MAC), (OTHER_HUB_ID, OTHER_HUB_MAC)):
            conn.execute(
                text(
                    "insert into hubs (id, name, mac_address, firmware_version) values (:id, :mac, :mac, 'unknown')"
                ),
                {"id": str(hub_id), "mac": mac},
            )
    yield engine, PostgresDeviceCommandRepository(sessionmaker(engine))
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("delete from device_commands where hub_id in (:a, :b)"),
            {"a": str(HUB_ID), "b": str(OTHER_HUB_ID)},
        )
        conn.execute(
            text("delete from hubs where id in (:a, :b)"), {"a": str(HUB_ID), "b": str(OTHER_HUB_ID)}
        )
        purge_devices(conn, HUB_MAC, OTHER_HUB_MAC)


def _put(repo_pair, *, hub_id: UUID, cmd_id: int, at: datetime) -> DeviceCommand:
    engine, repository = repo_pair
    command = repository.create(
        DeviceCommand.issue(
            command_type=CommandType.HUB_STATUS,
            payload={},
            source=CommandSource.SYSTEM,
            now=at,
            hub_id=hub_id,
            cmd_id=cmd_id,
        )
    )
    with engine.begin() as conn:
        conn.execute(
            text("update device_commands set created_at = :at where id = :id"), {"at": at, "id": command.id}
        )
    return repository.find(command.id)


def test_latest_cmd_ids_takes_the_newest_row_not_the_largest_number(repo) -> None:
    # 번호가 65535 에서 1 로 감겼으면 가장 최근 번호는 작은 쪽이다.
    _put(repo, hub_id=HUB_ID, cmd_id=65535, at=T0)
    _put(repo, hub_id=HUB_ID, cmd_id=2, at=T0 + timedelta(seconds=1))
    _put(repo, hub_id=OTHER_HUB_ID, cmd_id=10, at=T0)

    assert repo[1].latest_cmd_ids([HUB_MAC, OTHER_HUB_MAC, "9E:1F:00:00:0B:FF"]) == {
        HUB_MAC: 2,
        OTHER_HUB_MAC: 10,
    }


def test_latest_cmd_ids_of_nothing_is_empty(repo) -> None:
    assert repo[1].latest_cmd_ids([]) == {}


def test_find_latest_matches_the_number_column(repo) -> None:
    older = _put(repo, hub_id=HUB_ID, cmd_id=7, at=T0)
    newer = _put(repo, hub_id=HUB_ID, cmd_id=7, at=T0 + timedelta(seconds=1))
    _put(repo, hub_id=OTHER_HUB_ID, cmd_id=7, at=T0 + timedelta(seconds=2))

    found = repo[1].find_latest(hub_mac=HUB_MAC, cmd_id=7)

    assert found.id == newer.id != older.id


def test_find_all_by_hub_holds_commands_without_an_aircon(repo) -> None:
    first = _put(repo, hub_id=HUB_ID, cmd_id=1, at=T0)
    second = _put(repo, hub_id=HUB_ID, cmd_id=2, at=T0 + timedelta(seconds=1))
    _put(repo, hub_id=OTHER_HUB_ID, cmd_id=3, at=T0)

    rows = repo[1].find_all(store_id=ANY_STORE, hub_id=HUB_ID, limit=10)

    assert [row.id for row in rows] == [second.id, first.id]
