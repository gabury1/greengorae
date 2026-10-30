"""CommandAckService — 허브가 돌려준 ACK 로 명령 이력과 명령을 끝낸다.

서비스가 저장소 둘만 받으므로 대역 하나(`FakeRepo`)가 둘을 겸한다.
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


class FakeRepo:
    def __init__(self):
        self.settled = []
        self.device_acks = []
        # (hub_mac, mqtt_cmd_id) → DeviceCommand
        self.commands: dict = {}

    def settle(self, *, hub_id, cmd_id, outcome, now):
        # 서비스가 넘긴 결과와 시각을 그대로 담는다. 반환값은 바꾼 행 수다.
        self.settled.append({"hub_id": hub_id, "cmd_id": cmd_id, "outcome": outcome, "now": now})
        return 1

    # NOTE 대역이 콜백을 엔티티에 실제로 적용한다. 인자만 담아 두면, 끝난 명령을 막는
    #      엔티티 검사가 빠져도 테스트가 통과한다.
    def find_latest(self, *, hub_mac, mqtt_cmd_id):
        return self.commands.get((hub_mac, mqtt_cmd_id))

    def update(self, command_id, mutate):
        command = next(c for c in self.commands.values() if c.id == command_id)
        mutate(command)
        self.device_acks.append((command.id, command.status))
        return command


def _pending_command(*, hub_mac: str = _HUB_MAC, mqtt_cmd_id: int = 42) -> DeviceCommand:
    """`mark_sent` 까지 끝난 명령 하나 — ACK 를 기다리는 상태."""
    command = DeviceCommand.issue(
        command_type=CommandType.IR_SEND,
        payload={"power": True},
        source=CommandSource.MANUAL,
        now=datetime(2026, 8, 1, tzinfo=timezone.utc),
        aircon_id=uuid7(),
        member_id=uuid7(),
    )
    command.mark_sent(now=datetime(2026, 8, 1, tzinfo=timezone.utc), mqtt_cmd_id=mqtt_cmd_id)
    return command


def _service(repo: FakeRepo) -> CommandAckService:
    return CommandAckService(device_command_repository=repo, telemetry_repository=repo)


@pytest.mark.parametrize(("success", "outcome"), [(True, "success"), (False, "fail")])
def test_process_ack_records_success_or_failure(success, outcome):
    """허브가 보낸 성공 여부를 명령 이력에는 "success"/"fail" 로, 명령에는 ACKED/FAILED 로 남긴다."""
    repo = FakeRepo()
    command = _pending_command()
    repo.commands[(_HUB_MAC, 42)] = command

    _service(repo).process_ack(_HUB_MAC, 42, success)

    assert [(s["hub_id"], s["cmd_id"], s["outcome"]) for s in repo.settled] == [(_HUB_MAC, 42, outcome)]
    # 명령의 상태는 엔티티 메서드(`mark_acked` · `fail`)가 바꾼다.
    assert repo.device_acks == [(command.id, CommandStatus.ACKED if success else CommandStatus.FAILED)]


def test_an_ack_for_a_command_that_already_settled_is_refused_and_logged(caplog):
    """이미 끝난 명령에 ACK 가 또 오면(재전송 · 중복 배달) 상태를 되돌리지 않고 로그를 남긴다."""
    repo = FakeRepo()
    command = _pending_command(mqtt_cmd_id=9)
    command.fail("먼저 실패로 끝났다", now=datetime(2026, 8, 1, tzinfo=timezone.utc))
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
    """ACK 를 받은 시각은 서비스가 읽어 명령 이력과 명령에 같은 값으로 넘긴다.

    NOTE 이 테스트는 시각이 넘어오는지까지만 잰다. 그 값이 DB 에 그대로 찍히는지는
    `tests/integration/test_seam_repositories_db.py` 가 잰다.
    """
    repo = FakeRepo()
    command = _pending_command(mqtt_cmd_id=7)
    repo.commands[(_HUB_MAC, 7)] = command
    before = datetime.now(timezone.utc)

    _service(repo).process_ack(_HUB_MAC, 7, True)

    after = datetime.now(timezone.utc)
    now = repo.settled[0]["now"]
    assert now.tzinfo is not None, "naive datetime 을 내리면 저장 시각이 서버 로컬시간 가정에 흔들린다"
    assert before <= now <= after
    # 명령에도 같은 시각이 찍혔다.
    assert command.acked_at == now
