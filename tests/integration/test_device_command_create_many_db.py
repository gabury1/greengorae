"""`DeviceCommandRepository.create_many` · `find_scheduled_since` — 버킷 계산이 명령을 묶어 넣고, 이미 있는
자동 명령을 읽는다. 실 DB.

`create_many` 는 `.values()` 래칫이 칸을 안 보니 여기서 칸마다 잰다. 로컬 Postgres 가 없으면 skip.
가드 계약은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.common.error import AppException, DeviceErrorCode
from app.core.adapters.outbound.persistence.repositories.postgres_device_command_repository import (
    PostgresDeviceCommandRepository,
)
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums import CommandSource, CommandStatus, CommandType
from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

STORE_ID = UUID("019700ff-0000-7000-8000-0000000000a9")
HUB_ID = UUID("019700ff-0000-7000-8000-0000000000b9")
IR_NODE_ID = UUID("019700ff-0000-7000-8000-0000000000c9")
AIRCON_ID = UUID("019700ff-0000-7000-8000-0000000000e9")
OTHER_AIRCON_ID = UUID("019700ff-0000-7000-8000-0000000000ea")
MISSING_AIRCON_ID = UUID("019700ff-0000-7000-8000-0000000000eb")
HUB_MAC = f"B9:{str(HUB_ID)[-8:]}"
IR_NODE_MAC = f"B9:{str(IR_NODE_ID)[-8:]}"
TICK = datetime(2026, 11, 7, 3, 5, tzinfo=timezone.utc)
TTL_SECONDS = 600


@pytest.fixture()
def repo():
    engine = make_integration_engine(
        DB_URL, required_tables={"device_commands": "20261103_0001_command_numbers"}
    )
    _cleanup(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                "insert into stores (id, name, address, region, store_type, status) "
                "values (:id, '묶어 넣기 매장', '주소', '지역', 'CAFE', 'ACTIVE')"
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
        for aircon_id, name in ((AIRCON_ID, "홀"), (OTHER_AIRCON_ID, "주방")):
            conn.execute(
                text(
                    "insert into aircons (id, store_id, name, brand, protocol, rated_kw, status) "
                    "values (:id, :store, :name, 'WINIA', 'TCL112AC', 2.5, 'ACTIVE')"
                ),
                {"id": str(aircon_id), "store": str(STORE_ID), "name": name},
            )
        conn.execute(
            text(
                "insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status) "
                "values (:id, :aircon, :hub, :mac, 'IR_NODE', '1.0.0', 'ONLINE')"
            ),
            {"id": str(IR_NODE_ID), "aircon": str(AIRCON_ID), "hub": str(HUB_ID), "mac": IR_NODE_MAC},
        )
    yield PostgresDeviceCommandRepository(sessionmaker(engine), command_ttl_seconds=TTL_SECONDS)
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("delete from device_commands where hub_id = :hub"), {"hub": str(HUB_ID)})
        conn.execute(text("delete from nodes where id = :id"), {"id": str(IR_NODE_ID)})
        conn.execute(
            text("delete from aircons where id in (:a, :b)"), {"a": str(AIRCON_ID), "b": str(OTHER_AIRCON_ID)}
        )
        conn.execute(text("delete from hubs where id = :id"), {"id": str(HUB_ID)})
        purge_devices(conn, HUB_MAC, IR_NODE_MAC)
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})


def _auto(aircon_id: UUID, *, tick_at: datetime | None = TICK, cmd_id: int = 1) -> DeviceCommand:
    return DeviceCommand.issue(
        command_type=CommandType.IR_SEND,
        payload={"power": True, "temp": 23, "mode": 1},
        source=CommandSource.AUTO,
        now=TICK,
        aircon_id=aircon_id,
        node_id=IR_NODE_ID,
        hub_id=HUB_ID,
        store_id=STORE_ID,
        cmd_id=cmd_id,
        tick_at=tick_at,
    )


def test_create_many_puts_every_row_with_the_values_the_entity_carries(repo) -> None:
    first, second = _auto(AIRCON_ID, cmd_id=7), _auto(OTHER_AIRCON_ID, cmd_id=8)

    created = repo.create_many([first, second])

    assert {command.id for command in created} == {first.id, second.id}
    for issued in (first, second):
        stored = repo.find(issued.id)
        assert stored.status is CommandStatus.PENDING
        assert (stored.aircon_id, stored.node_id, stored.hub_id, stored.store_id) == (
            issued.aircon_id,
            IR_NODE_ID,
            HUB_ID,
            STORE_ID,
        )
        assert (stored.cmd_id, stored.tick_at, stored.source) == (issued.cmd_id, TICK, CommandSource.AUTO)
        assert stored.payload == issued.payload
        # 만료는 DB 시계 기준이다 — `create` 와 같다.
        assert abs(stored.expires_at - (stored.created_at + timedelta(seconds=TTL_SECONDS))) < timedelta(
            seconds=2
        )


def test_create_many_of_nothing_is_nothing(repo) -> None:
    assert repo.create_many([]) == []


def test_a_missing_target_fails_the_whole_batch(repo) -> None:
    good, bad = _auto(AIRCON_ID), _auto(MISSING_AIRCON_ID)

    with pytest.raises(AppException) as refused:
        repo.create_many([good, bad])

    assert refused.value.error_code is DeviceErrorCode.DASHBOARD_AIRCON_NOT_FOUND
    assert repo.find(good.id) is None


def test_find_scheduled_since_gives_auto_rows_of_that_tick_or_later(repo) -> None:
    older = _auto(AIRCON_ID, tick_at=TICK - timedelta(minutes=5))
    same = _auto(AIRCON_ID)
    newer = _auto(OTHER_AIRCON_ID, tick_at=TICK + timedelta(minutes=5))
    manual_like = _auto(AIRCON_ID, tick_at=None)
    repo.create_many([older, same, newer, manual_like])

    found = repo.find_scheduled_since(aircon_ids=[AIRCON_ID, OTHER_AIRCON_ID], tick_at=TICK)

    assert {command.id for command in found} == {same.id, newer.id}


def test_find_scheduled_since_only_looks_at_the_asked_aircons(repo) -> None:
    repo.create_many([_auto(AIRCON_ID), _auto(OTHER_AIRCON_ID)])

    found = repo.find_scheduled_since(aircon_ids=[OTHER_AIRCON_ID], tick_at=TICK)

    assert [command.aircon_id for command in found] == [OTHER_AIRCON_ID]
    assert repo.find_scheduled_since(aircon_ids=[], tick_at=TICK) == []
