"""CommandService — 기록된 명령을 허브로 발행한다. 허브 식별자 해석과 번호 확인만 한다.

허브는 자기 MAC 토픽만 구독하므로 발행 대상은 항상 MAC 이어야 한다. 이 해석을 호출자 규율에
맡기면 빠뜨렸을 때 예외 없이 명령이 유실된다. 그래서 send_command 가 해석을 직접 한다.
번호는 행을 넣을 때 허브별 카운터가 매긴다. 번호 없는 명령은 기록을 거치지 않은 것이라 보내지 않는다.
"""

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums import CommandSource, CommandType
from app.core.domain.services.device.command_service import CommandService
from app.core.ports.contracts.command import Command
from app.core.ports.contracts.hub_whitelist import HubWhitelistCommand

_HUB_UUID = "11111111-2222-3333-4444-555555555555"
_HUB_MAC = "AA:BB:CC:DD:EE:01"


class FakePublisher:
    def __init__(self):
        self.envelopes = []
        self.whitelists = []

    async def publish_commands(self, envelope):
        self.envelopes.append(envelope)

    async def publish_hub_whitelist(self, *, hub_mac, command):
        self.whitelists.append((hub_mac, command))


class FakeHubService:
    """UUID 하나만 아는 최소 해석기 — UUID 면 MAC 으로, 아니면 그대로 반환."""

    def resolve_mac(self, hub_id: str) -> str:
        return _HUB_MAC if hub_id == _HUB_UUID else hub_id


def _service(publisher: FakePublisher) -> CommandService:
    return CommandService(publisher=publisher, whitelist_publisher=publisher, hub_service=FakeHubService())


@pytest.mark.asyncio
async def test_send_command_resolves_uuid_to_mac_before_publishing():
    publisher = FakePublisher()

    await _service(publisher).send_command(_HUB_UUID, [Command(target="x", type="TEST", cmd_id=3)])

    assert publisher.envelopes[0].hub_id == _HUB_MAC


@pytest.mark.asyncio
async def test_send_command_passes_mac_through_and_keeps_the_number():
    publisher = FakePublisher()
    command = Command(target="x", type="TEST", cmd_id=42)

    await _service(publisher).send_command(_HUB_MAC, [command])

    assert publisher.envelopes[0].hub_id == _HUB_MAC
    assert publisher.envelopes[0].commands[0].cmd_id == 42


@pytest.mark.asyncio
async def test_a_command_without_a_number_is_not_sent():
    publisher = FakePublisher()

    with pytest.raises(ValueError):
        await _service(publisher).send_command(_HUB_MAC, [Command(target="x", type="TEST")])

    assert publisher.envelopes == []


def _whitelist_row(command_type=CommandType.SET_WHITELIST, payload=None) -> DeviceCommand:
    return DeviceCommand.issue(
        command_type=command_type,
        payload=payload or {"revision": 1_790_000_000, "addresses": ["11:22:33:44:55:01"]},
        source=CommandSource.MANUAL,
        member_id=uuid4(),
        now=datetime(2026, 11, 5, tzinfo=timezone.utc),
        hub_id=UUID(_HUB_UUID),
        store_id=uuid4(),
        cmd_id=5,
    )


@pytest.mark.asyncio
async def test_a_whitelist_is_published_to_the_resolved_hub_mac_with_revision_as_request_id():
    publisher = FakePublisher()

    await _service(publisher).send_whitelist(_HUB_UUID, _whitelist_row())

    assert publisher.whitelists == [
        (
            _HUB_MAC,
            HubWhitelistCommand(
                request_id=1_790_000_000, revision=1_790_000_000, addresses=("11:22:33:44:55:01",)
            ),
        )
    ]
    assert publisher.envelopes == []


@pytest.mark.asyncio
async def test_a_command_that_is_not_a_whitelist_is_not_sent_as_one():
    publisher = FakePublisher()

    with pytest.raises(ValueError):
        await _service(publisher).send_whitelist(_HUB_UUID, _whitelist_row(CommandType.HUB_RESTART, {}))

    assert publisher.whitelists == []
