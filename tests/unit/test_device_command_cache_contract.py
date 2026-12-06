"""진행 중 명령 저장소 계약 — 만들기 · 찾기 · 경합 · 끝난 명령 내려보내기 · 곁 색인.

계약 본문 `DeviceCommandCacheContract` 는 진짜 Valkey 통합 테스트
(`tests/integration/test_valkey_device_command_repository.py`)도 그대로 상속해 돌린다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums.command_source import CommandSource
from app.core.domain.models.device.enums.command_status import CommandStatus
from app.core.domain.models.device.enums.command_type import CommandType
from tests.in_memory_device_command_repository import InMemoryDeviceCommandRepository

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 6, 10, 0, 0, 123456, tzinfo=KST)
HUB_MAC = "AA:BB:CC:DD:EE:01"
# 저장소에 준 명령 유효 시간. 유효 시각이 없는 명령은 저장소가 이 값으로 채운다.
STORE_TTL_SECONDS = 600


def ir_command(
    *,
    aircon_id=None,
    hub_id=None,
    cmd_id: int = 1,
    now: datetime = NOW,
    source: CommandSource = CommandSource.AUTO,
    tick_at: datetime | None = None,
    ttl: timedelta | None = timedelta(minutes=10),
    hub_mac: str | None = HUB_MAC,
) -> DeviceCommand:
    return DeviceCommand.issue(
        command_type=CommandType.IR_SEND,
        payload={"power": True, "temp": 22.5, "nested": {"list": [1, {"deep": None}], "이름": "가"}},
        source=source,
        now=now,
        ttl=ttl,
        aircon_id=aircon_id or uuid4(),
        node_id=uuid4(),
        hub_id=hub_id or uuid4(),
        member_id=uuid4() if source is CommandSource.MANUAL else None,
        store_id=uuid4(),
        cmd_id=cmd_id,
        tick_at=tick_at,
        hub_mac=hub_mac,
    )


def hub_command(
    hub_id, command_type: CommandType = CommandType.SET_WHITELIST, cmd_id: int = 1, now: datetime = NOW
) -> DeviceCommand:
    return DeviceCommand.issue(
        command_type=command_type,
        payload={"revision": 1},
        source=CommandSource.SYSTEM,
        now=now,
        hub_id=hub_id,
        cmd_id=cmd_id,
        hub_mac=HUB_MAC,
    )


class DeviceCommandCacheContract:
    """하위 클래스가 `repo` 픽스처를 준다. 테스트마다 저장소는 비어 있다."""

    def test_every_field_comes_back_as_written(self, repo) -> None:
        command = ir_command(source=CommandSource.MANUAL, tick_at=NOW - timedelta(minutes=1), cmd_id=77)
        command.decision_id = uuid4()
        repo.create(command)

        found = repo.find(command.id)

        assert found == command
        assert found.created_at.utcoffset() == timedelta(hours=9)
        assert found.expires_at == NOW + timedelta(minutes=10)
        assert found.payload["nested"] == {"list": [1, {"deep": None}], "이름": "가"}

    def test_empty_fields_stay_empty(self, repo) -> None:
        command = hub_command(uuid4())
        repo.create(command)

        found = repo.find(command.id)

        assert found.id == command.id
        assert found.aircon_id is None and found.sent_at is None and found.acked_at is None

    def test_a_command_without_expiry_gets_the_stores_ttl(self, repo) -> None:
        command = hub_command(uuid4())
        assert command.expires_at is None

        created = repo.create(command)

        expected = command.created_at + timedelta(seconds=STORE_TTL_SECONDS)
        assert created.expires_at == expected
        assert repo.find(command.id).expires_at == expected
        assert repo.find_overdue(expired_before=expected - timedelta(seconds=1), limit=10) == []
        overdue = repo.find_overdue(expired_before=expected + timedelta(seconds=1), limit=10)
        assert [found.id for found in overdue] == [command.id]

    def test_a_command_keeps_its_own_expiry(self, repo) -> None:
        command = ir_command(ttl=timedelta(minutes=1))

        created = repo.create(command)

        assert created.expires_at == NOW + timedelta(minutes=1)

    def test_a_missing_command_is_none(self, repo) -> None:
        assert repo.find(uuid4()) is None

    def test_find_many_skips_missing_ids(self, repo) -> None:
        first, second = ir_command(cmd_id=1), ir_command(cmd_id=2)
        repo.create_many([first, second])

        found = repo.find_many([first.id, uuid4(), second.id])

        assert sorted(c.id for c in found) == sorted([first.id, second.id])

    def test_create_many_returns_stored_commands(self, repo) -> None:
        commands = [ir_command(cmd_id=n) for n in (1, 2, 3)]

        stored = repo.create_many(commands)

        assert {c.id for c in stored} == {c.id for c in commands}

    def test_creating_the_same_id_again_keeps_the_progressed_state(self, repo) -> None:
        command = ir_command()
        repo.create(command)
        repo.update(command.id, lambda c: c.mark_sent(now=NOW + timedelta(seconds=1)))

        again = repo.create(command)

        assert again.status is CommandStatus.SENT
        assert repo.find(command.id).status is CommandStatus.SENT

    def test_mark_sent_many_changes_only_pending(self, repo) -> None:
        pending, acked = ir_command(cmd_id=1), ir_command(cmd_id=2)
        repo.create_many([pending, acked])
        repo.update(acked.id, lambda c: c.mark_acked(now=NOW))
        sent_at = NOW + timedelta(seconds=5)

        changed = repo.mark_sent_many([pending.id, acked.id, uuid4()], now=sent_at)

        assert changed == 1
        assert repo.find(pending.id).status is CommandStatus.SENT
        assert repo.find(pending.id).sent_at == sent_at
        assert repo.find(acked.id).status is CommandStatus.ACKED
        assert repo.mark_sent_many([pending.id], now=sent_at) == 0
        assert repo.mark_sent_many([], now=sent_at) == 0

    def test_update_of_a_missing_command_is_not_found(self, repo) -> None:
        with pytest.raises(AppException) as raised:
            repo.update(uuid4(), lambda c: None)

        assert raised.value.error_code is DeviceErrorCode.COMMAND_NOT_FOUND

    def test_update_returns_and_stores_the_mutated_command(self, repo) -> None:
        command = ir_command()
        repo.create(command)

        updated = repo.update(command.id, lambda c: c.mark_sent(now=NOW))

        assert updated.status is CommandStatus.SENT
        assert repo.find(command.id) == updated

    def test_a_forbidden_transition_raises_and_leaves_the_stored_value(self, repo) -> None:
        command = ir_command()
        repo.create(command)
        repo.update(command.id, lambda c: c.mark_acked(now=NOW))
        before = repo.find(command.id)

        with pytest.raises(AppException) as raised:
            repo.update(command.id, lambda c: c.fail("late", now=NOW))

        assert raised.value.error_code is DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN
        assert repo.find(command.id) == before

    def test_update_runs_again_when_another_write_slips_in(self, repo) -> None:
        command = ir_command()
        repo.create(command)
        seen: list[CommandStatus] = []
        sent_at = NOW + timedelta(seconds=3)

        def mutate(current: DeviceCommand) -> None:
            seen.append(current.status)
            if len(seen) == 1:
                repo.mark_sent_many([command.id], now=sent_at)
            current.mark_acked(now=NOW + timedelta(seconds=9))

        updated = repo.update(command.id, mutate)

        assert seen == [CommandStatus.PENDING, CommandStatus.SENT]
        assert updated.status is CommandStatus.ACKED
        assert updated.sent_at == sent_at
        assert repo.find(command.id) == updated

    def test_a_settled_command_is_read_once_however_often_it_is_written(self, repo) -> None:
        command = ir_command()
        repo.create(command)
        repo.update(command.id, lambda c: c.mark_acked(now=NOW))
        repo.update(command.id, lambda c: None)
        repo.update(command.id, lambda c: None)

        settled = repo.read_settled(limit=10)

        assert [s.command.id for s in settled] == [command.id]
        assert settled[0].command.status is CommandStatus.ACKED

    def test_an_unsettled_command_is_not_read_as_settled(self, repo) -> None:
        repo.create(ir_command())

        assert repo.read_settled(limit=10) == []

    def test_settled_stays_until_forgotten(self, repo) -> None:
        command = ir_command()
        repo.create(command)
        repo.update(command.id, lambda c: c.fail("boom", now=NOW))

        first = repo.read_settled(limit=10)
        second = repo.read_settled(limit=10)
        repo.forget_settled([s.receipt for s in first])

        assert [s.receipt for s in first] == [s.receipt for s in second]
        assert repo.read_settled(limit=10) == []

    def test_forgetting_an_unknown_or_repeated_receipt_is_quiet(self, repo) -> None:
        command = ir_command()
        repo.create(command)
        repo.update(command.id, lambda c: c.mark_acked(now=NOW))
        receipts = [s.receipt for s in repo.read_settled(limit=10)]

        repo.forget_settled(receipts)
        repo.forget_settled(receipts)
        repo.forget_settled([])

        assert repo.read_settled(limit=10) == []

    def test_read_settled_stops_at_the_limit_and_forget_takes_only_the_given(self, repo) -> None:
        commands = [ir_command(cmd_id=n) for n in range(1, 6)]
        repo.create_many(commands)
        for command in commands:
            repo.update(command.id, lambda c: c.mark_acked(now=NOW))

        first = repo.read_settled(limit=2)
        repo.forget_settled([s.receipt for s in first])
        rest = repo.read_settled(limit=10)

        assert len(first) == 2
        assert len(rest) == 3
        assert {s.command.id for s in first}.isdisjoint({s.command.id for s in rest})

    def test_has_newer_is_false_for_a_lone_command(self, repo) -> None:
        command = ir_command()
        repo.create(command)

        assert repo.has_newer(command) is False

    def test_has_newer_sees_a_later_command_of_the_same_target_and_type(self, repo) -> None:
        aircon_id = uuid4()
        older = ir_command(aircon_id=aircon_id, cmd_id=1, now=NOW)
        newer = ir_command(aircon_id=aircon_id, cmd_id=2, now=NOW + timedelta(seconds=1))
        repo.create(older)
        repo.create(newer)

        assert repo.has_newer(older) is True
        assert repo.has_newer(newer) is False

    def test_has_newer_ignores_other_types_and_other_targets(self, repo) -> None:
        aircon_id = uuid4()
        command = ir_command(aircon_id=aircon_id, now=NOW)
        timing = DeviceCommand.issue(
            command_type=CommandType.IR_TIMING,
            payload={},
            source=CommandSource.AUTO,
            now=NOW + timedelta(seconds=5),
            aircon_id=aircon_id,
            cmd_id=3,
        )
        other_target = ir_command(now=NOW + timedelta(seconds=6), cmd_id=4)
        repo.create_many([command, timing, other_target])

        assert repo.has_newer(command) is False

    def test_an_older_command_created_later_does_not_move_the_latest_back(self, repo) -> None:
        aircon_id = uuid4()
        older = ir_command(aircon_id=aircon_id, cmd_id=1, now=NOW)
        newer = ir_command(aircon_id=aircon_id, cmd_id=2, now=NOW + timedelta(seconds=1))
        repo.create(newer)
        repo.create(older)

        assert repo.has_newer(older) is True
        assert repo.has_newer(newer) is False

    @pytest.mark.parametrize(
        "written", ["AA:BB:CC:DD:EE:01", "aa:bb:cc:dd:ee:01", "aabbccddee01", "AABBCCDDEE01"]
    )
    def test_find_latest_ignores_how_the_mac_is_written(self, repo, written: str) -> None:
        command = ir_command(cmd_id=900)
        repo.create(command)

        assert repo.find_latest(hub_mac=written, cmd_id=900).id == command.id

    def test_find_latest_of_an_unknown_number_or_hub_is_none(self, repo) -> None:
        repo.create(ir_command(cmd_id=900))

        assert repo.find_latest(hub_mac=HUB_MAC, cmd_id=901) is None
        assert repo.find_latest(hub_mac="AA:BB:CC:DD:EE:02", cmd_id=900) is None

    def test_find_scheduled_since_covers_the_same_tick_and_an_earlier_boundary(self, repo) -> None:
        aircon_id = uuid4()
        tick = NOW.replace(second=0, microsecond=0)
        command = ir_command(aircon_id=aircon_id, tick_at=tick)
        repo.create(command)

        same = repo.find_scheduled_since(aircon_ids=[aircon_id], tick_at=tick)
        earlier = repo.find_scheduled_since(aircon_ids=[aircon_id], tick_at=tick - timedelta(minutes=5))

        assert [c.id for c in same] == [command.id]
        assert [c.id for c in earlier] == [command.id]

    def test_find_scheduled_since_skips_a_later_boundary_and_other_aircons(self, repo) -> None:
        aircon_id = uuid4()
        tick = NOW.replace(second=0, microsecond=0)
        repo.create(ir_command(aircon_id=aircon_id, tick_at=tick))

        assert repo.find_scheduled_since(aircon_ids=[aircon_id], tick_at=tick + timedelta(minutes=5)) == []
        assert repo.find_scheduled_since(aircon_ids=[uuid4()], tick_at=tick) == []
        assert repo.find_scheduled_since(aircon_ids=[], tick_at=tick) == []

    def test_find_scheduled_since_skips_commands_without_a_tick(self, repo) -> None:
        aircon_id = uuid4()
        repo.create(ir_command(aircon_id=aircon_id, source=CommandSource.MANUAL))

        assert repo.find_scheduled_since(aircon_ids=[aircon_id], tick_at=NOW - timedelta(days=1)) == []

    def test_find_scheduled_since_gives_the_latest_tick_of_each_aircon(self, repo) -> None:
        aircon_id = uuid4()
        tick = NOW.replace(second=0, microsecond=0)
        repo.create(ir_command(aircon_id=aircon_id, tick_at=tick, cmd_id=1))
        later = ir_command(aircon_id=aircon_id, tick_at=tick + timedelta(minutes=5), cmd_id=2)
        repo.create(later)

        found = repo.find_scheduled_since(aircon_ids=[aircon_id], tick_at=tick + timedelta(minutes=5))

        assert [c.id for c in found] == [later.id]

    def test_find_unsent_gives_pending_non_auto_commands_in_the_range(self, repo) -> None:
        manual = ir_command(source=CommandSource.MANUAL, cmd_id=1)
        auto = ir_command(source=CommandSource.AUTO, cmd_id=2)
        sent = ir_command(source=CommandSource.MANUAL, cmd_id=3)
        outside = ir_command(source=CommandSource.MANUAL, cmd_id=4, now=NOW + timedelta(hours=1))
        repo.create_many([manual, auto, sent, outside])
        repo.update(sent.id, lambda c: c.mark_sent(now=NOW))

        found = repo.find_unsent(created_after=NOW, created_before=NOW + timedelta(minutes=1))

        assert [c.id for c in found] == [manual.id]

    def test_find_unsent_range_is_closed_at_the_start_and_open_at_the_end(self, repo) -> None:
        command = ir_command(source=CommandSource.MANUAL)
        repo.create(command)

        assert len(repo.find_unsent(created_after=NOW, created_before=NOW + timedelta(seconds=1))) == 1
        assert repo.find_unsent(created_after=NOW - timedelta(seconds=1), created_before=NOW) == []

    def test_find_open_gives_unsettled_commands_of_that_hub_and_type(self, repo) -> None:
        hub_id = uuid4()
        pending = hub_command(hub_id, cmd_id=1)
        sent = hub_command(hub_id, cmd_id=2)
        acked = hub_command(hub_id, cmd_id=3)
        other_type = hub_command(hub_id, CommandType.HUB_RESTART, cmd_id=4)
        other_hub = hub_command(uuid4(), cmd_id=5)
        repo.create_many([pending, sent, acked, other_type, other_hub])
        repo.update(sent.id, lambda c: c.mark_sent(now=NOW))
        repo.update(acked.id, lambda c: c.mark_acked(now=NOW))

        found = repo.find_open(hub_id=hub_id, command_type=CommandType.SET_WHITELIST)

        assert sorted(c.id for c in found) == sorted([pending.id, sent.id])

    def test_find_open_of_a_type_that_does_not_target_a_hub_is_refused(self, repo) -> None:
        with pytest.raises(ValueError):
            repo.find_open(hub_id=uuid4(), command_type=CommandType.IR_SEND)

    def test_find_overdue_gives_unsettled_commands_past_their_expiry(self, repo) -> None:
        late = ir_command(cmd_id=1, ttl=timedelta(minutes=1))
        fresh = ir_command(cmd_id=2, ttl=timedelta(minutes=30))
        done = ir_command(cmd_id=3, ttl=timedelta(minutes=1))
        repo.create_many([late, fresh, done])
        repo.update(done.id, lambda c: c.mark_acked(now=NOW))

        found = repo.find_overdue(expired_before=NOW + timedelta(minutes=5), limit=10)

        assert [c.id for c in found] == [late.id]

    def test_find_overdue_stops_at_the_limit(self, repo) -> None:
        repo.create_many([ir_command(cmd_id=n, ttl=timedelta(minutes=1)) for n in range(1, 8)])

        assert len(repo.find_overdue(expired_before=NOW + timedelta(minutes=5), limit=3)) == 3


class TestInMemoryDeviceCommandRepository(DeviceCommandCacheContract):
    @pytest.fixture()
    def repo(self):
        return InMemoryDeviceCommandRepository(command_ttl_seconds=STORE_TTL_SECONDS)
