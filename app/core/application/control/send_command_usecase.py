"""application · Usecase — 기록된 명령 한 건을 허브로 보내고 SENT 로 적는다. 제어 워커가 부른다."""

import logging
from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.core.application.control.command_sender import (
    HUB_GONE_REASON,
    ROUTE_CHANGED_REASON,
    SUPERSEDED_REASON,
    CommandSender,
)
from app.core.domain.services.device.command_service import CommandService
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository

__all__ = ["HUB_GONE_REASON", "ROUTE_CHANGED_REASON", "SUPERSEDED_REASON", "SendCommandUsecase"]

logger = logging.getLogger(__name__)


class SendCommandUsecase:
    """수동 제어 · 설정 · 화이트리스트 명령 한 건을 보낸다. 큐에는 명령 id 만 오고 본문은 행에 있다."""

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

    async def execute(self, command_id: UUID) -> None:
        """명령 행을 읽어 보낼 것이면 허브로 보내고 SENT 로 적는다.

        1. 행을 읽는다. 없거나 PENDING 이 아니면(이미 나갔거나 끝났다) 아무것도 하지 않는다
        2. 거르고 보내고 SENT 로 적는다(`CommandSender.send`). 만료 · 더 새 명령 · 허브 없음 · 연결
           바뀜이면 보내지 않고 끝낸다

        Raises:
            브로커에 닿지 못하면 발행 예외를 그대로 올린다. 행은 PENDING 그대로라, 큐 메시지가
            다시 오거나 와치독이 다시 넣으면 그때 다시 나간다.
        """
        # 1
        command = self.device_command_repository.find(command_id)
        if command is None:
            logger.warning("send command: unknown command id=%s", command_id)
            return
        if not command.is_pending():
            return

        # 2
        await self.sender.send(command, now=self.clock())
