"""application · Usecase — 스케줄러가 기록한 자동 명령 묶음을 보내고 SENT 를 한 번에 적는다. 제어 워커가 부른다."""

from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.core.application.control.command_sender import CommandSender
from app.core.domain.services.device.command_service import CommandService
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository


class SendCommandBundleUsecase:
    """자동 명령 묶음 하나를 보낸다. 큐에는 명령 id 묶음만 오고 본문은 행에 있다."""

    def __init__(
        self,
        device_command_repository: DeviceCommandRepository,
        hub_repository: HubRepository,
        node_repository: NodeRepository,
        command_service: CommandService,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.device_command_repository = device_command_repository
        self.sender = CommandSender(
            device_command_repository, hub_repository, node_repository, command_service
        )
        self.clock = clock

    async def execute(self, command_ids: list[UUID]) -> None:
        """묶음을 읽어 PENDING 인 것을 차례로 보내고, 다 보낸 뒤 SENT 를 한 문장으로 적는다.

        1. 묶음을 조회 한 번으로 읽는다. 없거나 PENDING 이 아닌 것(이미 나갔거나 끝났다)은 건너뛴다
        2. 메시지에 실린 차례대로 거르고 보낸다(`CommandSender.send`). 명령마다 상태를 적지 않는다
        3. 보낸 것을 `mark_sent_many` 한 번으로 SENT 로 적는다. 그 사이 ACK 가 먼저 와 끝난 행은
           저장소가 건드리지 않는다

        Raises:
            브로커에 닿지 못하면 그 자리에서 멈추고 발행 예외를 그대로 올린다. SENT 는 하나도 적지
            않는다. 메시지가 다시 오면 아직 PENDING 인 것을 같은 번호로 다시 보낸다. 끊기기 전에
            보낸 것도 다시 나가지만, 같은 설정을 한 번 더 보내는 것이라 결과는 같다.
        """
        now = self.clock()

        # 1
        by_id = {command.id: command for command in self.device_command_repository.find_many(command_ids)}

        # 2
        sent: list[UUID] = []
        for command_id in command_ids:
            command = by_id.get(command_id)
            if command is None or not command.is_pending():
                continue
            if await self.sender.send(command, now=now, mark_sent=False):
                sent.append(command.id)

        # 3
        if sent:
            self.device_command_repository.mark_sent_many(sent, now=now)
