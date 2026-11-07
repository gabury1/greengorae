"""application · Usecase — 기록된 명령 한 건을 허브로 보내고 SENT 로 적는다. 제어 워커가 부른다."""

import logging
from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums.command_type import CommandType
from app.core.domain.services.device.command_service import CommandService
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository
from app.core.ports.repositories.store_scope import ANY_STORE

logger = logging.getLogger(__name__)

# DB `error_message` 는 화면까지 나가는 값이라 고정 문구만 싣는다.
HUB_GONE_REASON = "명령을 보낼 허브를 찾을 수 없습니다"
SUPERSEDED_REASON = "더 새 명령이 있어 보내지 않았습니다"
ROUTE_CHANGED_REASON = "기록한 뒤 장치 연결이 바뀌어 보내지 않았습니다"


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
        self.hub_repository = hub_repository
        self.node_repository = node_repository
        self.command_service = command_service
        self.clock = clock

    async def execute(self, command_id: UUID) -> None:
        """명령 행을 읽어 보낼 것이면 허브로 보내고 SENT 로 적는다.

        1. 행을 읽는다. 없거나 PENDING 이 아니면(이미 나갔거나 끝났다) 아무것도 하지 않는다
        2. 유효 시간이 지났으면 보내지 않고 EXPIRED 로 끝낸다
        3. 같은 대상 · 같은 종류에 더 새 명령이 있으면 보내지 않고 FAILED 로 끝낸다. 큐는 순서를
           지키지 않아, 연달아 누른 22도 → 23도 중 22도가 나중에 올 수 있다
        4. 지나갈 허브와 대상 노드를 찾는다. 허브가 없거나, 기록한 뒤 노드가 다른 허브로 옮겼거나,
           IR 명령인데 노드가 다른 에어컨에 붙었으면 보내지 않고 FAILED 로 끝낸다
        5. wire 명령(`Command`, 허브로 실제로 나가는 모양)으로 옮겨 발행한다. 번호는 기록할 때 정해진
           행의 것 그대로다. 다시 보내도 같은 번호다. 화이트리스트는 명령 묶음이 아니라 화이트리스트
           메시지로 보낸다. 펌웨어가 둘을 한 메시지에 받지 않는다
        6. SENT 로 적는다. 그 사이 ACK 가 먼저 와 이미 끝났으면 그대로 둔다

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
        now = self.clock()
        if command.is_expired(now):
            settle(self.device_command_repository, command.id, lambda row: row.expire(now=now))
            return

        # 3
        if self.device_command_repository.has_newer(command):
            settle(
                self.device_command_repository, command.id, lambda row: row.fail(SUPERSEDED_REASON, now=now)
            )
            return

        # 4
        node = self.node_repository.find(command.node_id) if command.node_id else None
        hub_id = command.hub_id or (node.hub_id if node else None)
        hub = self.hub_repository.find(store_id=ANY_STORE, hub_id=hub_id) if hub_id else None
        if hub is None:
            settle(self.device_command_repository, command.id, lambda row: row.fail(HUB_GONE_REASON, now=now))
            return
        if route_changed(command, node):
            settle(
                self.device_command_repository,
                command.id,
                lambda row: row.fail(ROUTE_CHANGED_REASON, now=now),
            )
            return

        # 5
        if command.command_type is CommandType.SET_WHITELIST:
            await self.command_service.send_whitelist(hub.mac_address, command)
        else:
            wire_command = command.to_command(node_mac=node.mac_address if node else None)
            await self.command_service.send_command(hub.mac_address, [wire_command])

        # 6
        settle(
            self.device_command_repository,
            command.id,
            lambda row: row.mark_sent(now=now),
        )


def settle(
    repository: DeviceCommandRepository, command_id: UUID, mutate: Callable[[DeviceCommand], None]
) -> None:
    """행을 고친다. 그 사이 ACK 가 먼저 와 이미 끝난 명령이면(FORBIDDEN) 그대로 둔다."""
    try:
        repository.update(command_id, mutate)
    except AppException as refused:
        if refused.error_code is not DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN:
            raise
        logger.info("send command: command %s settled before it could be recorded", command_id)


def route_changed(command: DeviceCommand, node) -> bool:
    """기록한 뒤 노드의 연결이 바뀌었나. 노드를 거치지 않는 허브 명령은 바뀔 것이 없다.

    노드가 다른 허브로 옮겼으면 바뀐 것이다. IR 명령은 에어컨을 겨냥하므로, 노드가 다른 에어컨에
    붙었어도 바뀐 것이다. 설정 · 테스트 명령은 노드 자체가 대상이라 에어컨 짝은 보지 않는다.
    """
    if node is None:
        return False
    if command.hub_id is not None and node.hub_id != command.hub_id:
        return True
    return command.aircon_id is not None and node.aircon_id != command.aircon_id
