"""`SendCommandBundleUsecase` — 스케줄러가 기록한 자동 명령 묶음을 보내고, 다 보낸 뒤 SENT 를 한 번에 적는다.

묶음은 조회 한 번으로 읽는다. PENDING 인 것만 보내고, 보내기 직전 거르기(만료 · 더 새 명령 · 연결 바뀜)는
수동 명령과 같다. 중간에 브로커가 끊기면 SENT 를 하나도 적지 않고 예외를 올린다. 메시지가 다시 오면
아직 PENDING 인 것을 같은 번호로 다시 보낸다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app.core.application.control.send_command_bundle_usecase import SendCommandBundleUsecase
from app.core.application.control.send_command_usecase import (
    HUB_GONE_REASON,
    ROUTE_CHANGED_REASON,
    SUPERSEDED_REASON,
)
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums import CommandSource, CommandStatus, CommandType

NOW = datetime(2026, 11, 6, 3, 5, tzinfo=timezone.utc)
HUB_ID = UUID("019701ce-0000-7000-8000-000000000061")
OTHER_HUB_ID = UUID("019701ce-0000-7000-8000-000000000069")
HUB_MAC = "44:B1:76:17:0D:2B"


class _Commands:
    """명령 저장소 대역. 묶음 조회 · 묶음 SENT 를 센다. `newer` 에 든 id 는 더 새 명령이 있는 것으로 본다."""

    def __init__(self, *rows: DeviceCommand, newer: frozenset = frozenset()) -> None:
        self.rows = {row.id: row for row in rows}
        self.newer = newer
        self.find_many_calls = 0
        self.marked: list[list[UUID]] = []
        self.updated: list[UUID] = []

    def find_many(self, command_ids):
        self.find_many_calls += 1
        return [self.rows[i] for i in command_ids if i in self.rows]

    def has_newer(self, command: DeviceCommand) -> bool:
        return command.id in self.newer

    def update(self, command_id: UUID, mutate) -> DeviceCommand:
        self.updated.append(command_id)
        mutate(self.rows[command_id])
        return self.rows[command_id]

    def mark_sent_many(self, command_ids, *, now: datetime) -> int:
        self.marked.append(list(command_ids))
        for command_id in command_ids:
            row = self.rows[command_id]
            if row.is_pending():
                row.mark_sent(now=now)
        return len(command_ids)


class _Hubs:
    """허브 저장소 대역. 묶음 조회와 한 건 조회를 따로 센다. HUB_ID 만 있는 허브다."""

    def __init__(self) -> None:
        self.find_calls = 0
        self.find_many_calls = 0

    def find(self, *, store_id, hub_id: UUID, for_update: bool = False):
        self.find_calls += 1
        return SimpleNamespace(id=hub_id, mac_address=HUB_MAC) if hub_id == HUB_ID else None

    def find_many(self, *, store_id, hub_ids):
        self.find_many_calls += 1
        return [SimpleNamespace(id=hub_id, mac_address=HUB_MAC) for hub_id in hub_ids if hub_id == HUB_ID]


class _Nodes:
    """노드 저장소 대역. 묶음 조회와 한 건 조회를 따로 센다."""

    def __init__(self, nodes: dict | None = None) -> None:
        self.nodes = nodes or {}
        self.find_calls = 0
        self.find_many_calls = 0

    def find(self, node_id: UUID, *, for_update: bool = False):
        self.find_calls += 1
        return self.nodes.get(node_id)

    def find_many(self, node_ids):
        self.find_many_calls += 1
        return [self.nodes[node_id] for node_id in node_ids if node_id in self.nodes]


class _Sender:
    """`CommandService` 대역. `fail_at` 번째(0부터) 발행에서 브로커가 끊긴다."""

    def __init__(self, fail_at: int | None = None) -> None:
        self.sent: list[int] = []
        self.fail_at = fail_at

    async def send_command(self, hub_id: str, commands) -> None:
        if self.fail_at is not None and len(self.sent) == self.fail_at:
            raise ConnectionError("broker down")
        self.sent.extend(command.cmd_id for command in commands)

    async def send_whitelist(self, hub_id: str, command) -> None:
        raise AssertionError("자동 묶음에는 화이트리스트가 없다")


def _auto(cmd_id: int, *, ttl=timedelta(minutes=10), hub_id: UUID = HUB_ID, node=None) -> DeviceCommand:
    node_id = node.id if node else uuid4()
    return DeviceCommand.issue(
        command_type=CommandType.IR_SEND,
        payload={"power": True},
        source=CommandSource.AUTO,
        now=NOW,
        ttl=ttl,
        aircon_id=node.aircon_id if node else uuid4(),
        node_id=node_id,
        hub_id=hub_id,
        cmd_id=cmd_id,
        tick_at=NOW,
    )


def _node(hub_id: UUID = HUB_ID):
    return SimpleNamespace(id=uuid4(), hub_id=hub_id, aircon_id=uuid4(), mac_address="9E:1F:00:00:0B:01")


def _usecase(
    commands: _Commands, sender: _Sender, nodes: _Nodes, *, now: datetime = NOW, hubs: _Hubs | None = None
):
    return SendCommandBundleUsecase(
        device_command_repository=commands,
        hub_repository=hubs or _Hubs(),
        node_repository=nodes,
        command_service=sender,
        clock=lambda: now,
    )


def _bundle(*count_or_nodes):
    nodes = [_node() for _ in range(count_or_nodes[0])]
    rows = [_auto(i + 1, node=node) for i, node in enumerate(nodes)]
    return rows, _Nodes({node.id: node for node in nodes})


@pytest.mark.asyncio
async def test_the_whole_bundle_is_read_once_sent_then_marked_sent_in_one_statement() -> None:
    rows, nodes = _bundle(3)
    commands, sender = _Commands(*rows), _Sender()

    await _usecase(commands, sender, nodes).execute([row.id for row in rows])

    assert sender.sent == [1, 2, 3]
    assert commands.find_many_calls == 1
    assert commands.marked == [[row.id for row in rows]]
    # 명령마다 상태를 쓰지 않는다
    assert commands.updated == []
    assert all(row.status is CommandStatus.SENT and row.sent_at == NOW for row in rows)


@pytest.mark.asyncio
async def test_a_broker_drop_mid_bundle_raises_and_marks_nothing_sent() -> None:
    rows, nodes = _bundle(3)
    commands, sender = _Commands(*rows), _Sender(fail_at=1)

    with pytest.raises(ConnectionError):
        await _usecase(commands, sender, nodes).execute([row.id for row in rows])

    assert commands.marked == []
    assert all(row.status is CommandStatus.PENDING for row in rows)


@pytest.mark.asyncio
async def test_coming_again_sends_only_what_is_still_pending_with_the_same_numbers() -> None:
    rows, nodes = _bundle(3)
    rows[0].mark_sent(now=NOW)
    rows[0].mark_acked(now=NOW)
    commands, sender = _Commands(*rows), _Sender()

    await _usecase(commands, sender, nodes).execute([row.id for row in rows])

    assert sender.sent == [2, 3]
    assert commands.marked == [[rows[1].id, rows[2].id]]
    assert rows[0].status is CommandStatus.ACKED


@pytest.mark.asyncio
async def test_late_expired_and_rerouted_commands_are_settled_without_being_sent() -> None:
    moved = _node(hub_id=OTHER_HUB_ID)
    kept, superseded_node, expired_node = _node(), _node(), _node()
    late = _auto(1, node=superseded_node)
    expired = _auto(2, node=expired_node, ttl=timedelta(seconds=1))
    rerouted = _auto(3, node=SimpleNamespace(id=moved.id, aircon_id=moved.aircon_id))
    fine = _auto(4, node=kept)
    nodes = _Nodes({n.id: n for n in (moved, kept, superseded_node, expired_node)})
    commands, sender = _Commands(late, expired, rerouted, fine, newer=frozenset({late.id})), _Sender()

    await _usecase(commands, sender, nodes, now=NOW + timedelta(seconds=5)).execute(
        [late.id, expired.id, rerouted.id, fine.id]
    )

    assert sender.sent == [4]
    assert (late.status, late.error_message) == (CommandStatus.FAILED, SUPERSEDED_REASON)
    assert expired.status is CommandStatus.EXPIRED
    assert (rerouted.status, rerouted.error_message) == (CommandStatus.FAILED, ROUTE_CHANGED_REASON)
    assert commands.marked == [[fine.id]]


@pytest.mark.asyncio
async def test_nothing_left_to_send_marks_nothing() -> None:
    commands, sender = _Commands(), _Sender()

    await _usecase(commands, sender, _Nodes()).execute([uuid4()])

    assert sender.sent == []
    assert commands.marked == []


@pytest.mark.asyncio
async def test_nodes_and_hubs_are_read_once_each_however_many_commands_the_bundle_has() -> None:
    rows, nodes = _bundle(20)
    commands, sender, hubs = _Commands(*rows), _Sender(), _Hubs()

    await _usecase(commands, sender, nodes, hubs=hubs).execute([row.id for row in rows])

    assert sender.sent == list(range(1, 21))
    assert (nodes.find_many_calls, hubs.find_many_calls) == (1, 1)
    assert (nodes.find_calls, hubs.find_calls) == (0, 0)


@pytest.mark.asyncio
async def test_a_hub_that_is_gone_is_settled_from_the_preloaded_hubs() -> None:
    node = _node(hub_id=OTHER_HUB_ID)
    gone = _auto(1, node=node, hub_id=OTHER_HUB_ID)
    kept_node = _node()
    kept = _auto(2, node=kept_node)
    commands, sender, hubs = _Commands(gone, kept), _Sender(), _Hubs()
    nodes = _Nodes({node.id: node, kept_node.id: kept_node})

    await _usecase(commands, sender, nodes, hubs=hubs).execute([gone.id, kept.id])

    assert sender.sent == [2]
    assert (gone.status, gone.error_message) == (CommandStatus.FAILED, HUB_GONE_REASON)
    assert (hubs.find_many_calls, hubs.find_calls) == (1, 0)


@pytest.mark.asyncio
async def test_a_command_without_a_hub_id_goes_through_its_nodes_hub() -> None:
    node = _node()
    row = _auto(1, node=node, hub_id=None)
    commands, sender, hubs = _Commands(row), _Sender(), _Hubs()

    await _usecase(commands, sender, _Nodes({node.id: node}), hubs=hubs).execute([row.id])

    assert sender.sent == [1]
    assert (hubs.find_many_calls, hubs.find_calls) == (1, 0)


@pytest.mark.asyncio
async def test_a_bundle_with_nothing_pending_reads_no_nodes_or_hubs() -> None:
    nodes, hubs = _Nodes(), _Hubs()

    await _usecase(_Commands(), _Sender(), nodes, hubs=hubs).execute([uuid4()])

    assert (nodes.find_many_calls, hubs.find_many_calls) == (0, 0)
