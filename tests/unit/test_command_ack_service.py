"""CommandAckService — 허브가 돌려준 ACK 로 명령을 끝낸다.

명령 이력은 `device_commands` 한 표다. ACK 는 (허브 MAC, 번호)로 그 허브의 최근 행을 찾아 끝낸다.
"""

import logging
from datetime import datetime, timezone

import pytest
from uuid6 import uuid7

from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums.command_source import CommandSource
from app.core.domain.models.device.enums.command_status import CommandStatus
from app.core.domain.models.device.enums.command_type import CommandType
from app.core.domain.services.device.command_ack_service import CommandAckService

_HUB_MAC = "AA:BB:CC:DD:EE:01"
_ISSUED_AT = datetime(2026, 8, 1, tzinfo=timezone.utc)


class FakeRepo:
    def __init__(self):
        self.device_acks = []
        # (hub_mac, cmd_id) → DeviceCommand
        self.commands: dict = {}

    # NOTE 대역이 콜백을 엔티티에 실제로 적용한다. 인자만 담아 두면, 끝난 명령을 막는
    #      엔티티 검사가 빠져도 테스트가 통과한다.
    def find_latest(self, *, hub_mac, cmd_id):
        return self.commands.get((hub_mac, cmd_id))

    def find_open(self, *, hub_id, command_type):
        return [
            c
            for c in self.commands.values()
            if c.hub_id == hub_id
            and c.command_type is command_type
            and c.status in (CommandStatus.PENDING, CommandStatus.SENT)
        ]

    def update(self, command_id, mutate):
        command = next(c for c in self.commands.values() if c.id == command_id)
        mutate(command)
        self.device_acks.append((command.id, command.status))
        return command


def _issued(*, cmd_id: int = 42, command_type: CommandType = CommandType.IR_SEND) -> DeviceCommand:
    """기록만 된 명령 — 번호는 기록할 때 이미 정해져 있다."""
    return DeviceCommand.issue(
        command_type=command_type,
        payload={"power": True} if command_type is CommandType.IR_SEND else {},
        source=CommandSource.MANUAL,
        now=_ISSUED_AT,
        aircon_id=uuid7() if command_type is CommandType.IR_SEND else None,
        node_id=None if command_type is CommandType.IR_SEND else uuid7(),
        hub_id=uuid7(),
        member_id=uuid7(),
        store_id=uuid7(),
        cmd_id=cmd_id,
    )


def _sent(*, cmd_id: int = 42) -> DeviceCommand:
    """`mark_sent` 까지 끝난 명령 하나 — ACK 를 기다리는 상태."""
    command = _issued(cmd_id=cmd_id)
    command.mark_sent(now=_ISSUED_AT)
    return command


def _service(repo: FakeRepo) -> CommandAckService:
    return CommandAckService(device_command_repository=repo)


@pytest.mark.parametrize(("success", "status"), [(True, CommandStatus.ACKED), (False, CommandStatus.FAILED)])
def test_process_ack_settles_the_command(success, status):
    """허브가 보낸 성공 여부대로 명령을 ACKED · FAILED 로 끝낸다."""
    repo = FakeRepo()
    command = _sent()
    repo.commands[(_HUB_MAC, 42)] = command

    _service(repo).process_ack(_HUB_MAC, 42, success)

    # 명령의 상태는 엔티티 메서드(`mark_acked` · `fail`)가 바꾼다.
    assert repo.device_acks == [(command.id, status)]


def test_an_ack_that_beats_the_send_marking_still_ends_acked():
    """발행 직후 ACK 가 `mark_sent` 보다 먼저 오면 행은 아직 PENDING 이다. 그래도 ACKED 로 끝난다.

    번호를 기록할 때 매기므로 ACK 가 행을 찾는 데 `mark_sent` 를 기다릴 필요가 없다.
    """
    repo = FakeRepo()
    command = _issued()
    repo.commands[(_HUB_MAC, 42)] = command

    _service(repo).process_ack(_HUB_MAC, 42, True)

    assert command.status is CommandStatus.ACKED


def test_an_ack_settles_a_settings_command_too():
    """설정 명령도 같은 장부에 번호와 함께 기록되므로 ACK 가 그 행을 끝낸다."""
    repo = FakeRepo()
    command = _issued(cmd_id=5, command_type=CommandType.SET_INTERVAL)
    command.mark_sent(now=_ISSUED_AT)
    repo.commands[(_HUB_MAC, 5)] = command

    _service(repo).process_ack(_HUB_MAC, 5, True)

    assert command.status is CommandStatus.ACKED


def test_an_ack_for_a_command_that_already_settled_is_refused_and_logged(caplog):
    """이미 끝난 명령에 ACK 가 또 오면(재전송 · 중복 배달) 상태를 되돌리지 않고 로그를 남긴다."""
    repo = FakeRepo()
    command = _sent(cmd_id=9)
    command.fail("먼저 실패로 끝났다", now=_ISSUED_AT)
    repo.commands[(_HUB_MAC, 9)] = command

    with caplog.at_level(logging.WARNING):
        _service(repo).process_ack(_HUB_MAC, 9, True)

    # 상태가 그대로다.
    assert command.status is CommandStatus.FAILED
    assert command.acked_at is None
    # 거절했다는 사실이 로그로 남는다.
    assert any("already settled" in record.message for record in caplog.records)


def test_an_ack_for_an_unknown_command_is_logged_and_does_not_raise():
    """모르는 명령의 ACK 는 예외를 올리지 않고, 어떤 명령도 건드리지 않는다."""
    repo = FakeRepo()

    _service(repo).process_ack(_HUB_MAC, 404, True)

    assert repo.device_acks == []


def test_process_ack_supplies_the_ack_time_from_the_app_clock():
    """ACK 를 받은 시각은 서비스가 읽어 명령에 넘긴다.

    NOTE 이 테스트는 시각이 넘어오는지까지만 잰다. 그 값이 DB 에 그대로 찍히는지는
    `tests/integration/test_seam_repositories_db.py` 가 잰다.
    """
    repo = FakeRepo()
    command = _sent(cmd_id=7)
    repo.commands[(_HUB_MAC, 7)] = command
    before = datetime.now(timezone.utc)

    _service(repo).process_ack(_HUB_MAC, 7, True)

    after = datetime.now(timezone.utc)
    assert command.acked_at is not None
    assert command.acked_at.tzinfo is not None, (
        "naive datetime 을 내리면 저장 시각이 서버 로컬시간 가정에 흔들린다"
    )
    assert before <= command.acked_at <= after


_WHITELIST_HUB = uuid7()


def _whitelist(revision: int, *, sent: bool = True) -> DeviceCommand:
    command = DeviceCommand.issue(
        command_type=CommandType.SET_WHITELIST,
        payload={"revision": revision, "addresses": []},
        source=CommandSource.MANUAL,
        now=_ISSUED_AT,
        hub_id=_WHITELIST_HUB,
        member_id=uuid7(),
        store_id=uuid7(),
        cmd_id=revision,
    )
    if sent:
        command.mark_sent(now=_ISSUED_AT)
    return command


class TestProcessWhitelistReport:
    """화이트리스트에는 ACK 가 없다. 허브가 상태 보고에 실은 확정 revision 으로 행을 끝낸다."""

    def _repo(self, *commands: DeviceCommand) -> FakeRepo:
        repo = FakeRepo()
        for command in commands:
            repo.commands[(_HUB_MAC, command.cmd_id)] = command
        return repo

    def test_rows_up_to_the_confirmed_revision_end_acked(self):
        older, confirmed, newer = _whitelist(41), _whitelist(42, sent=False), _whitelist(43)
        repo = self._repo(older, confirmed, newer)

        _service(repo).process_whitelist_report(
            _WHITELIST_HUB, {"phase": "applied_saved", "stored_revision": 42}, now=_ISSUED_AT
        )

        assert (older.status, confirmed.status, newer.status) == (
            CommandStatus.ACKED,
            CommandStatus.ACKED,
            CommandStatus.SENT,
        )

    def test_a_report_that_has_not_confirmed_anything_changes_nothing(self):
        row = _whitelist(42)
        repo = self._repo(row)

        _service(repo).process_whitelist_report(
            _WHITELIST_HUB, {"phase": "accepted", "stored_revision": 42}, now=_ISSUED_AT
        )

        assert row.status is CommandStatus.SENT
        assert repo.device_acks == []

    def test_other_hubs_rows_are_not_touched(self):
        row = _whitelist(42)
        repo = self._repo(row)

        _service(repo).process_whitelist_report(
            uuid7(), {"phase": "applied_saved", "stored_revision": 42}, now=_ISSUED_AT
        )

        assert row.status is CommandStatus.SENT
