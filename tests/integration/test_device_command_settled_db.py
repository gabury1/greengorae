"""`add_settled_many` — 끝난 명령을 받은 값 그대로 DB 에 넣는 슬롯. 실 DB."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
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
T0 = datetime(2026, 12, 1, 3, 0, tzinfo=timezone.utc)


@pytest.fixture()
def repo():
    engine = make_integration_engine(
        DB_URL, required_tables={"device_commands": "20261103_0001_command_numbers"}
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
    yield engine, PostgresDeviceCommandRepository(sessionmaker(engine))
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("delete from device_commands where hub_id = :id"), {"id": str(HUB_ID)})
        conn.execute(text("delete from hubs where id = :id"), {"id": str(HUB_ID)})
        purge_devices(conn, HUB_MAC)


def _issued(cmd_id: int, *, hub_id: UUID = HUB_ID) -> DeviceCommand:
    return DeviceCommand.issue(
        command_type=CommandType.HUB_STATUS,
        payload={},
        source=CommandSource.SYSTEM,
        now=T0 + timedelta(seconds=cmd_id),
        ttl=timedelta(minutes=10),
        hub_id=hub_id,
        cmd_id=cmd_id,
    )


def _acked(cmd_id: int, *, hub_id: UUID = HUB_ID) -> DeviceCommand:
    command = _issued(cmd_id, hub_id=hub_id)
    command.mark_sent(now=command.created_at + timedelta(seconds=1))
    command.mark_acked(now=command.created_at + timedelta(seconds=2))
    return command


def _stored(engine, command_id: UUID):
    with engine.connect() as conn:
        return (
            conn.execute(
                text(
                    "select status, created_at, sent_at, acked_at, expires_at, error_message"
                    " from device_commands where id = :id"
                ),
                {"id": str(command_id)},
            )
            .mappings()
            .all()
        )


def test_the_received_times_are_stored_as_they_are(repo) -> None:
    engine, repository = repo
    command = _acked(1)

    assert repository.add_settled_many([command]) == 1

    [row] = _stored(engine, command.id)
    assert row["status"] == "ACKED"
    assert row["created_at"] == command.created_at
    assert row["sent_at"] == command.sent_at
    assert row["acked_at"] == command.acked_at
    assert row["expires_at"] == command.expires_at


def test_putting_the_same_batch_twice_leaves_one_row_each(repo) -> None:
    engine, repository = repo
    batch = [_acked(1), _acked(2)]

    assert repository.add_settled_many(batch) == 2
    assert repository.add_settled_many(batch) == 0

    assert all(len(_stored(engine, command.id)) == 1 for command in batch)


def test_acked_failed_and_expired_keep_the_check_constraints(repo) -> None:
    engine, repository = repo
    acked = _acked(1)
    failed = _issued(2)
    failed.mark_sent(now=failed.created_at + timedelta(seconds=1))
    failed.fail("허브가 응답하지 않음", now=failed.created_at + timedelta(seconds=2))
    expired = _issued(3)
    expired.expire(now=expired.expires_at + timedelta(seconds=1))

    assert repository.add_settled_many([acked, failed, expired]) == 3

    assert [_stored(engine, c.id)[0]["status"] for c in (acked, failed, expired)] == [
        CommandStatus.ACKED.value,
        CommandStatus.FAILED.value,
        CommandStatus.EXPIRED.value,
    ]
    assert _stored(engine, failed.id)[0]["error_message"] == "허브가 응답하지 않음"


def test_a_command_whose_target_is_gone_is_skipped_and_the_rest_go_in(repo, caplog) -> None:
    engine, repository = repo
    kept = [_acked(1), _acked(2)]
    orphan = _acked(3, hub_id=uuid4())

    assert repository.add_settled_many([kept[0], orphan, kept[1]]) == 2

    assert all(len(_stored(engine, c.id)) == 1 for c in kept)
    assert _stored(engine, orphan.id) == []
    assert str(orphan.id) in caplog.text


def test_nothing_to_put_is_zero(repo) -> None:
    assert repo[1].add_settled_many([]) == 0
