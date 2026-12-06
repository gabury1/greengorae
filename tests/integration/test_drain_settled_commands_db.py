"""Valkey 에서 끝난 명령이 DB 로 내려가는 흐름 — 실제 Valkey 와 실제 DB."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
import valkey
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.cache.valkey_device_command_repository import ValkeyDeviceCommandRepository
from app.core.adapters.outbound.persistence.repositories.postgres_device_command_repository import (
    PostgresDeviceCommandRepository,
)
from app.core.application.control.drain_settled_commands_usecase import DrainSettledCommandsUsecase
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums import CommandSource, CommandType
from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

HUB_MAC = "9E:1F:00:00:0D:01"
HUB_ID = UUID("019701ce-0000-7000-8000-000000000d01")
CACHE_URL_ENV = "TEMPIO_TEST_CACHE_URL"


def _cache_url() -> str:
    url = os.environ.get(CACHE_URL_ENV, "")
    if url:
        return url
    reason = f"{CACHE_URL_ENV} 가 없어 Valkey → DB 내리기 테스트를 건너뛴다"
    if os.environ.get("TEMPIO_REQUIRE_CACHE") == "1":
        raise RuntimeError(f"TEMPIO_REQUIRE_CACHE=1 — {reason}")
    pytest.skip(reason)


def _clear(client: valkey.Valkey) -> None:
    for key in client.scan_iter(match="gg:*"):
        client.delete(key)


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("delete from device_commands where hub_id = :id"), {"id": str(HUB_ID)})
        conn.execute(text("delete from hubs where id = :id"), {"id": str(HUB_ID)})
        purge_devices(conn, HUB_MAC)


@pytest.fixture()
def stores():
    url = _cache_url()
    engine = make_integration_engine(
        DB_URL, required_tables={"device_commands": "20261103_0001_command_numbers"}
    )
    client = valkey.Valkey.from_url(url)
    _clear(client)
    _cleanup(engine)
    with engine.begin() as conn:
        seed_devices(conn, (HUB_MAC, "HUB"))
        conn.execute(
            text(
                "insert into hubs (id, name, mac_address, firmware_version) values (:id, :mac, :mac, 'unknown')"
            ),
            {"id": str(HUB_ID), "mac": HUB_MAC},
        )
    yield engine, ValkeyDeviceCommandRepository(client), PostgresDeviceCommandRepository(sessionmaker(engine))
    _clear(client)
    client.close()
    _cleanup(engine)
    engine.dispose()


@pytest.mark.asyncio
async def test_an_acked_command_in_valkey_lands_in_the_db_with_its_own_times(stores) -> None:
    engine, cache_repo, db_repo = stores
    now = datetime.now(timezone.utc).replace(microsecond=0)
    command = cache_repo.create(
        DeviceCommand.issue(
            command_type=CommandType.HUB_STATUS,
            payload={},
            source=CommandSource.SYSTEM,
            now=now,
            ttl=timedelta(minutes=10),
            hub_mac=HUB_MAC,
            hub_id=HUB_ID,
            cmd_id=7,
        )
    )
    assert cache_repo.mark_sent_many([command.id], now=now + timedelta(seconds=1)) == 1
    found = cache_repo.find_latest(hub_mac=HUB_MAC, cmd_id=7)
    acked = cache_repo.update(found.id, lambda c: c.mark_acked(now=now + timedelta(seconds=2)))

    sleeps: list[float] = []

    async def no_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    usecase = DrainSettledCommandsUsecase(
        cache_repo,
        db_repo,
        batch=250,
        drain_period=timedelta(0),
        interval=timedelta(seconds=1),
        expire_grace=timedelta(seconds=300),
        sleep=no_sleep,
    )
    result = await usecase.execute(at=now)

    assert result.drained == 1
    with engine.connect() as conn:
        [row] = (
            conn.execute(
                text(
                    "select status, created_at, sent_at, acked_at, expires_at from device_commands where id = :id"
                ),
                {"id": str(command.id)},
            )
            .mappings()
            .all()
        )
    assert row["status"] == "ACKED"
    assert row["created_at"] == acked.created_at
    assert row["sent_at"] == acked.sent_at
    assert row["acked_at"] == acked.acked_at
    assert row["expires_at"] == acked.expires_at
    assert cache_repo.read_settled(limit=10) == []
