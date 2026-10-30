"""CommandAckService — 허브가 돌려준 ACK 가 명령을 종착시킨다.

ACK 정착은 발행을 모른다. 생성자에 publisher · `HubService` 가 없고, 저장소 둘만 받는다.
옛 구독기(`container.py` 의 `subscriber.on_ack`)와 저장 워커가 같은 인스턴스 모양을 쓴다.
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
        # 원자 `settle` — 서비스가 bool 을 어휘로 번역해 내리는지, 시각을 함께
        # 내리는지가 여기서 보인다. 0행 무음이라 반환은 rowcount 다.
        self.settled.append({"hub_id": hub_id, "cmd_id": cmd_id, "outcome": outcome, "now": now})
        return 1

    # device_commands 쪽은 정본 R(`find_latest`) + U(`update`) 를 탄다.
    # NOTE **대역이 엔티티에 콜백을 실제로 먹인다.** 인자만 담아 두면 어댑터가 종착 방어를
    #    안 걸어도 테스트가 초록이 된다.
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
def test_process_ack_translates_the_bool_into_the_settle_vocabulary(success, outcome):
    """bool 플래그는 서비스 경계에서 끝난다 — 저장소 포트에는 `outcome=` 어휘로 내린다.

    MQTT 구독자가 넘기는 와이어 모양(`on_ack(hub_id, cmd_id, success)`)은 그대로 두되,
    두 업무 전이를 bool 로 가르던 것을 원자 `settle` 의 어휘로 바꾼 것이 배치표 §8 이다.
    `device_commands` 쪽은 bool 을 두 엔티티 행위로 갈라 내린다 — 그 비대칭도 함께 잰다.
    """
    repo = FakeRepo()
    command = _pending_command()
    repo.commands[(_HUB_MAC, 42)] = command

    _service(repo).process_ack(_HUB_MAC, 42, success)

    assert [(s["hub_id"], s["cmd_id"], s["outcome"]) for s in repo.settled] == [(_HUB_MAC, 42, outcome)]
    # bool 이 두 엔티티 행위로 갈렸다 — SQL SET 절이 아니라 `mark_acked`/`fail` 이 정한다.
    assert repo.device_acks == [(command.id, CommandStatus.ACKED if success else CommandStatus.FAILED)]


def test_an_ack_for_a_command_that_already_settled_is_refused_and_logged(caplog):
    """중복 배달·재전송으로 끝난 명령에 ACK 가 또 오면 **되돌리지 않는다.**

    구 `update_device_command_ack` 은 그 판정을 `WHERE status IN ('PENDING','SENT')` 로
    했다 — 도메인 규칙(끝난 명령은 다시 못 바꾼다)이 SQL 술어에 있었고, 걸러진 경우
    **조용한 0행**이라 아무도 몰랐다. 이제 `DeviceCommand.mark_acked` 가 거절하고,
    거절됐다는 사실이 로그로 남는다.
    """
    repo = FakeRepo()
    command = _pending_command(mqtt_cmd_id=9)
    command.fail("먼저 실패로 끝났다", now=datetime(2026, 8, 1, tzinfo=timezone.utc))
    repo.commands[(_HUB_MAC, 9)] = command

    with caplog.at_level(logging.WARNING):
        _service(repo).process_ack(_HUB_MAC, 9, True)

    # 종착이 안 풀렸다.
    assert command.status is CommandStatus.FAILED
    assert command.acked_at is None
    # 조용히 넘어가지 않는다 — 구 슬롯의 0행 무음이 여기서 보이게 됐다.
    assert any("already settled" in record.message for record in caplog.records)


def test_an_ack_for_an_unknown_command_is_logged_and_does_not_raise():
    """MQTT 콜백이라 올려도 받을 곳이 없다 — 구 슬롯의 0행 무음과 같은 결말이되, 로그가 남는다."""
    repo = FakeRepo()

    _service(repo).process_ack(_HUB_MAC, 404, True)

    assert repo.device_acks == []


def test_process_ack_supplies_the_ack_time_from_the_app_clock():
    """`acked_at` 은 DB 시계가 아니라 서비스가 읽어 내리는 앱 시계다(clock 규약 §3).

    전에는 어댑터가 `func.now()` 로 직접 찍었다. 어댑터·포트는 시계를 주입받지 않으므로
    그 값이 문장 밖에서 와야 한다.
    NOTE 이 테스트는 "시각이 실려 온다"까지만 잰다 — 그 값이 DB 에 그대로 찍히는지는
    실 DB 쪽(`test_seam_repositories_db` 의 command_logs 그물)이 잰다.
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
    # 같은 값이 엔티티에도 실렸다 — `acked_at` 은 이제 `mark_acked` 가 정한다.
    assert command.acked_at == now
