"""CommandService — 기록된 명령을 허브로 발행한다. 허브 식별자 해석과 번호 확인만 한다.

허브는 자기 MAC 토픽만 구독하므로 발행 대상은 항상 MAC 이어야 한다. 이 해석을 호출자 규율에
맡기면 빠뜨렸을 때 예외 없이 명령이 유실된다. 그래서 send_command 가 해석을 직접 한다.
번호는 행을 넣을 때 허브별 카운터가 매긴다. 번호 없는 명령은 기록을 거치지 않은 것이라 보내지 않는다.
"""

import pytest

from app.core.domain.services.device.command_service import CommandService
from app.core.ports.contracts.command import Command

_HUB_UUID = "11111111-2222-3333-4444-555555555555"
_HUB_MAC = "AA:BB:CC:DD:EE:01"


class FakePublisher:
    def __init__(self):
        self.envelopes = []

    async def publish_commands(self, envelope):
        self.envelopes.append(envelope)


class FakeHubService:
    """UUID 하나만 아는 최소 해석기 — UUID 면 MAC 으로, 아니면 그대로 반환."""

    def resolve_mac(self, hub_id: str) -> str:
        return _HUB_MAC if hub_id == _HUB_UUID else hub_id


def _service(publisher: FakePublisher) -> CommandService:
    return CommandService(publisher=publisher, hub_service=FakeHubService())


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
