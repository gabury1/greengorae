"""domain · Service — 기록된 명령을 허브로 내보낸다. 번호는 기록할 때 이미 정해져 있다."""

import logging

from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums.command_type import CommandType
from app.core.domain.services.device.hub_service import HubService
from app.core.ports.contracts.command import Command, CommandEnvelope
from app.core.ports.contracts.hub_whitelist import HubWhitelistCommand
from app.core.ports.external.message_broker import CommandPublisher, HubWhitelistPublisher

logger = logging.getLogger(__name__)


class CommandService:
    """허브 식별자를 MAC 으로 풀고 MQTT 로 발행한다. 기록 · 번호 매기기는 하지 않는다."""

    def __init__(
        self,
        publisher: CommandPublisher,
        hub_service: HubService,
        whitelist_publisher: HubWhitelistPublisher,
    ):
        self.publisher = publisher
        self.hub_service = hub_service
        self.whitelist_publisher = whitelist_publisher

    async def send_command(self, hub_id: str, commands: list[Command]) -> None:
        """명령을 허브에 발행한다. 식별자 해석 → 발행.

        `hub_id` 는 UUID(내부 id)와 MAC 둘 다 받는다. 허브는 자기 MAC 토픽만 구독하므로 해석을
        빠뜨리면 예외 없이 명령이 유실된다. 그래서 해석을 호출자 규율에 맡기지 않고 여기서 한다.

        Raises:
            ValueError: 번호(`cmd_id`)가 없는 명령이 섞여 있다. 번호는 행을 넣을 때 매기므로,
                없으면 기록을 거치지 않고 온 명령이다.
            발행이 실패하면 발행기의 예외가 그대로 올라온다.
        """
        missing = [command for command in commands if command.cmd_id == 0]
        if missing:
            raise ValueError(f"번호 없는 명령은 보내지 않는다: {[command.type for command in missing]}")
        hub_mac = self.hub_service.resolve_mac(hub_id)
        await self.publisher.publish_commands(CommandEnvelope(hub_id=hub_mac, commands=commands))

    async def send_whitelist(self, hub_id: str, command: DeviceCommand) -> None:
        """화이트리스트 명령을 허브에 화이트리스트 메시지로 발행한다. 식별자 해석은 `send_command` 와 같다.

        펌웨어는 화이트리스트를 명령 묶음과 다른 메시지로 받는다. `request_id` 는 `revision` 과 같은
        값이다. 허브는 이 메시지에 ACK 를 하지 않고, 확정한 revision 을 상태 보고에 싣는다.

        Raises:
            ValueError: 화이트리스트 명령이 아니다.
            발행이 실패하면 발행기의 예외가 그대로 올라온다.
        """
        if command.command_type is not CommandType.SET_WHITELIST:
            raise ValueError(f"화이트리스트 명령이 아니다: {command.command_type}")
        revision = command.payload["revision"]
        message = HubWhitelistCommand(
            request_id=revision, revision=revision, addresses=tuple(command.payload["addresses"])
        )
        hub_mac = self.hub_service.resolve_mac(hub_id)
        await self.whitelist_publisher.publish_hub_whitelist(hub_mac=hub_mac, command=message)
