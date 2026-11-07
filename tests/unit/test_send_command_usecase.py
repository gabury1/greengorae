"""`SendCommandUsecase` — 제어 워커가 명령 행 하나를 읽어 허브로 보내고 SENT 로 적는다.

보내는 것은 PENDING 이고 만료 전인 행뿐이다. 브로커에 닿지 못하면 행을 PENDING 그대로 두고
예외를 올린다. 그러면 큐 메시지가 다시 오거나 와치독이 다시 넣는다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app.core.application.control.send_command_usecase import (
    ROUTE_CHANGED_REASON,
    SUPERSEDED_REASON,
    SendCommandUsecase,
)
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums import CommandSource, CommandStatus, CommandType
from app.core.ports.contracts.command import Command, CommandEnvelope

NOW = datetime(2026, 11, 4, 3, 0, tzinfo=timezone.utc)
HUB_ID = UUID("019701ce-0000-7000-8000-000000000051")
NODE_ID = UUID("019701ce-0000-7000-8000-000000000052")
HUB_MAC = "44:B1:76:17:0D:2A"
NODE_MAC = "9E:1F:00:00:0A:02"


class _Commands:
    """명령 저장소 대역. `ack_first` 면 확정 직전에 ACK 가 먼저 와 행이 ACKED 가 된다."""

    def __init__(self, *rows: DeviceCommand, ack_first: bool = False, newer: bool = False) -> None:
        self.rows = {row.id: row for row in rows}
        self.ack_first = ack_first
        self.newer = newer

    def has_newer(self, command: DeviceCommand) -> bool:
        return self.newer

    def find(self, command_id: UUID, *, for_update: bool = False):
        return self.rows.get(command_id)

    def update(self, command_id: UUID, mutate) -> DeviceCommand:
        row = self.rows[command_id]
        if self.ack_first:
            row.mark_acked(now=NOW)
        mutate(row)
        return row


class _Hubs:
    def find(self, *, store_id, hub_id: UUID, for_update: bool = False):
        return SimpleNamespace(id=hub_id, mac_address=HUB_MAC) if hub_id == HUB_ID else None


class _Nodes:
    """노드 대역. 기본은 기록 때와 같은 허브 · 에어컨에 붙어 있다."""

    def __init__(self, *, hub_id: UUID = HUB_ID, aircon_id: UUID | None = None) -> None:
        self.hub_id = hub_id
        self.aircon_id = aircon_id

    def find(self, node_id: UUID, *, for_update: bool = False):
        if node_id != NODE_ID:
            return None
        return SimpleNamespace(id=node_id, hub_id=self.hub_id, aircon_id=self.aircon_id, mac_address=NODE_MAC)


class _Sender:
    """`CommandService` 대역. 보낸 봉투 · 화이트리스트를 적어 둔다. 번호는 매기지 않는다(행의 것이다)."""

    def __init__(self, fail: Exception | None = None) -> None:
        self.sent: list[CommandEnvelope] = []
        self.whitelists: list[tuple[str, DeviceCommand]] = []
        self.fail = fail

    async def send_whitelist(self, hub_id: str, command: DeviceCommand) -> None:
        if self.fail is not None:
            raise self.fail
        self.whitelists.append((hub_id, command))

    async def send_command(self, hub_id: str, commands: list[Command]) -> None:
        if self.fail is not None:
            raise self.fail
        self.sent.append(CommandEnvelope(hub_id=hub_id, commands=commands))


AIRCON_ID = UUID("019701ce-0000-7000-8000-000000000053")
STORE_ID = UUID("019701ce-0000-7000-8000-000000000054")


def _row(command_type=CommandType.IR_SEND, *, ttl=timedelta(minutes=3), **targets) -> DeviceCommand:
    targets = targets or {"aircon_id": AIRCON_ID, "node_id": NODE_ID, "hub_id": HUB_ID}
    return DeviceCommand.issue(
        command_type=command_type,
        payload={"power": True},
        source=CommandSource.MANUAL,
        member_id=uuid4(),
        now=NOW,
        ttl=ttl,
        store_id=STORE_ID,
        cmd_id=7,
        **targets,
    )


def _usecase(
    commands: _Commands, sender: _Sender, *, now: datetime = NOW, nodes: _Nodes | None = None
) -> SendCommandUsecase:
    return SendCommandUsecase(
        device_command_repository=commands,
        hub_repository=_Hubs(),
        node_repository=nodes or _Nodes(aircon_id=AIRCON_ID),
        command_service=sender,
        clock=lambda: now,
    )


@pytest.mark.asyncio
async def test_a_pending_command_goes_to_its_hub_and_is_marked_sent() -> None:
    row = _row()
    sender = _Sender()

    await _usecase(_Commands(row), sender).execute(row.id)

    [envelope] = sender.sent
    assert envelope.hub_id == HUB_MAC
    # 허브로 나가는 번호는 기록할 때 정해진 행의 번호다.
    assert [(c.type, c.target, c.payload, c.cmd_id) for c in envelope.commands] == [
        ("IR_SEND", NODE_MAC, {"power": True}, 7)
    ]
    assert (row.status, row.sent_at, row.cmd_id) == (CommandStatus.SENT, NOW, 7)


@pytest.mark.asyncio
async def test_a_hub_command_goes_to_the_hub_itself() -> None:
    row = _row(CommandType.HUB_RESTART, hub_id=HUB_ID)
    sender = _Sender()

    await _usecase(_Commands(row), sender).execute(row.id)

    # 봉투는 그 허브의 토픽으로 가고, 명령의 대상은 비운다(펌웨어는 빈 대상만 허브 명령으로 받는다).
    assert sender.sent[0].hub_id == HUB_MAC
    assert [(c.type, c.target) for c in sender.sent[0].commands] == [("HUB_RESTART", "")]


@pytest.mark.asyncio
async def test_a_whitelist_goes_to_its_hub_as_a_whitelist_message_and_is_marked_sent() -> None:
    row = DeviceCommand.issue(
        command_type=CommandType.SET_WHITELIST,
        payload={"revision": 1_790_000_000, "addresses": ["11:22:33:44:55:01"]},
        source=CommandSource.MANUAL,
        member_id=uuid4(),
        now=NOW,
        hub_id=HUB_ID,
        store_id=STORE_ID,
        cmd_id=7,
    )
    sender = _Sender()

    await _usecase(_Commands(row), sender).execute(row.id)

    assert sender.sent == []
    assert sender.whitelists == [(HUB_MAC, row)]
    assert (row.status, row.sent_at) == (CommandStatus.SENT, NOW)


@pytest.mark.asyncio
async def test_a_node_command_without_hub_id_finds_the_hub_through_the_node() -> None:
    row = _row(CommandType.TEST, node_id=NODE_ID)
    sender = _Sender()

    await _usecase(_Commands(row), sender).execute(row.id)

    assert sender.sent[0].hub_id == HUB_MAC


@pytest.mark.asyncio
async def test_an_unknown_id_sends_nothing() -> None:
    sender = _Sender()

    await _usecase(_Commands(), sender).execute(uuid4())

    assert sender.sent == []


@pytest.mark.asyncio
async def test_a_command_that_already_left_is_not_sent_again() -> None:
    row = _row()
    row.mark_sent(now=NOW)
    sender = _Sender()

    await _usecase(_Commands(row), sender).execute(row.id)

    assert sender.sent == []


@pytest.mark.asyncio
async def test_an_expired_command_is_not_sent_and_ends_as_expired() -> None:
    row = _row(ttl=timedelta(seconds=30))
    sender = _Sender()

    await _usecase(_Commands(row), sender, now=NOW + timedelta(minutes=1)).execute(row.id)

    assert sender.sent == []
    assert row.status is CommandStatus.EXPIRED


@pytest.mark.asyncio
async def test_a_command_whose_hub_is_gone_ends_as_failed() -> None:
    row = _row(CommandType.HUB_STATUS, hub_id=uuid4())
    sender = _Sender()

    await _usecase(_Commands(row), sender).execute(row.id)

    assert sender.sent == []
    assert row.status is CommandStatus.FAILED


@pytest.mark.asyncio
async def test_a_broker_failure_leaves_the_command_pending_and_raises() -> None:
    row = _row()

    with pytest.raises(ConnectionError):
        await _usecase(_Commands(row), _Sender(fail=ConnectionError("broker down"))).execute(row.id)

    assert row.status is CommandStatus.PENDING


@pytest.mark.asyncio
async def test_a_command_sent_again_after_a_broker_failure_keeps_its_number() -> None:
    # 와치독이 다시 넣은 작업이다. 번호가 바뀌면 첫 시도가 사실 나갔을 때 허브가 같은 명령을 두 번 받는다.
    row = _row()
    with pytest.raises(ConnectionError):
        await _usecase(_Commands(row), _Sender(fail=ConnectionError("broker down"))).execute(row.id)
    sender = _Sender()

    await _usecase(_Commands(row), sender).execute(row.id)

    assert [c.cmd_id for c in sender.sent[0].commands] == [7]
    assert (row.status, row.cmd_id) == (CommandStatus.SENT, 7)


@pytest.mark.asyncio
async def test_an_ack_that_arrives_before_the_mark_is_not_an_error() -> None:
    row = _row()

    await _usecase(_Commands(row, ack_first=True), _Sender()).execute(row.id)

    assert row.status is CommandStatus.ACKED


@pytest.mark.asyncio
async def test_an_older_command_with_a_newer_one_behind_it_is_not_sent() -> None:
    # 22도 → 23도를 연달아 눌렀는데 큐에서 순서가 바뀌어 22도가 나중에 왔다.
    row = _row()
    sender = _Sender()

    await _usecase(_Commands(row, newer=True), sender).execute(row.id)

    assert sender.sent == []
    assert row.status is CommandStatus.FAILED
    assert row.error_message == SUPERSEDED_REASON


@pytest.mark.asyncio
async def test_a_node_that_moved_to_another_hub_is_not_sent_to() -> None:
    row = _row(CommandType.TEST, node_id=NODE_ID, hub_id=HUB_ID)
    sender = _Sender()

    await _usecase(_Commands(row), sender, nodes=_Nodes(hub_id=uuid4())).execute(row.id)

    assert sender.sent == []
    assert (row.status, row.error_message) == (CommandStatus.FAILED, ROUTE_CHANGED_REASON)


@pytest.mark.asyncio
async def test_an_ir_node_paired_to_another_aircon_is_not_sent_to() -> None:
    row = _row()
    sender = _Sender()

    await _usecase(_Commands(row), sender, nodes=_Nodes(aircon_id=uuid4())).execute(row.id)

    assert sender.sent == []
    assert (row.status, row.error_message) == (CommandStatus.FAILED, ROUTE_CHANGED_REASON)


@pytest.mark.asyncio
async def test_a_node_command_does_not_care_which_aircon_the_node_serves() -> None:
    # 설정 · 테스트 명령은 노드 자체가 대상이다. 에어컨 짝이 바뀌어도 그 노드로 간다.
    row = _row(CommandType.SET_INTERVAL, node_id=NODE_ID, hub_id=HUB_ID)
    sender = _Sender()

    await _usecase(_Commands(row), sender, nodes=_Nodes(aircon_id=uuid4())).execute(row.id)

    assert len(sender.sent) == 1
