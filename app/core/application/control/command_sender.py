"""application · Helper — 기록된 명령 한 건을 보내기 직전에 거르고 허브로 보낸다.

수동 명령(`SendCommandUsecase`)과 자동 명령 묶음(`SendCommandBundleUsecase`)이 같은 거르기를 쓴다.
"""

import logging
from datetime import datetime
from typing import Callable, Sequence
from uuid import UUID

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums.command_type import CommandType
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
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


class PreloadedTargets:
    """묶음을 보내기 전에 한 번에 읽어 둔 노드와 허브. 없는 id 는 `None` 이다.

    `CommandSender.send` 가 명령마다 저장소를 부르지 않고 여기서 찾는다. 묶음을 시작할 때의 값이라,
    보내는 사이에 바뀐 노드 · 허브는 반영하지 않는다.
    """

    def __init__(self, nodes: Sequence[Node], hubs: Sequence[Hub]):
        self.nodes_by_id = {node.id: node for node in nodes}
        self.hubs_by_id = {hub.id: hub for hub in hubs}

    def node(self, node_id: UUID) -> Node | None:
        return self.nodes_by_id.get(node_id)

    def hub(self, hub_id: UUID) -> Hub | None:
        return self.hubs_by_id.get(hub_id)


def target_hub_id(command: DeviceCommand, node: Node | None) -> UUID | None:
    """명령이 지나갈 허브 id. 명령에 기록한 것이 먼저고, 없으면 대상 노드가 속한 허브다."""
    return command.hub_id or (node.hub_id if node else None)


class CommandSender:
    """PENDING 인 명령 한 건을 거르고 보낸다. 행을 읽는 일과 큐는 모른다."""

    def __init__(
        self,
        device_command_repository: DeviceCommandRepository,
        hub_repository: HubRepository,
        node_repository: NodeRepository,
        command_service: CommandService,
    ):
        self.device_command_repository = device_command_repository
        self.hub_repository = hub_repository
        self.node_repository = node_repository
        self.command_service = command_service

    async def send(
        self,
        command: DeviceCommand,
        *,
        now: datetime,
        mark_sent: bool = True,
        targets: PreloadedTargets | None = None,
    ) -> bool:
        """명령을 보낼 것이면 허브로 보낸다. 보냈으면 참이다.

        1. 유효 시간이 지났으면 보내지 않고 EXPIRED 로 끝낸다
        2. 같은 대상 · 같은 종류에 더 새 명령이 있으면 보내지 않고 FAILED 로 끝낸다. 큐는 순서를
           지키지 않아, 연달아 누른 22도 → 23도 중 22도가 나중에 올 수 있다
        3. 지나갈 허브와 대상 노드를 찾는다. `targets` 가 있으면 미리 읽어 둔 것에서, 없으면 저장소에서
           명령마다 읽는다. 허브가 없거나, 기록한 뒤 노드가 다른 허브로 옮겼거나,
           IR 명령인데 노드가 다른 에어컨에 붙었으면 보내지 않고 FAILED 로 끝낸다
        4. 발행한다. 번호는 기록할 때 정해진 행의 것 그대로다. 다시 보내도 같은 번호다. 화이트리스트는
           명령 묶음이 아니라 화이트리스트 메시지로 보낸다. 펌웨어가 둘을 한 메시지에 받지 않는다
        5. `mark_sent` 면 SENT 로 적는다. 그 사이 ACK 가 먼저 와 이미 끝났으면 그대로 둔다. 자동 묶음은
           거짓으로 불러, 묶음을 다 보낸 뒤 한 번에 적는다

        Args:
            command: PENDING 인 명령. 부르는 쪽이 이미 골랐다.
            now: 지금 시각.
            mark_sent: 보낸 뒤 이 명령의 SENT 를 여기서 적을지.
            targets: 묶음이 미리 읽어 둔 노드와 허브. 한 건씩 보내는 호출은 주지 않는다.
        Raises:
            브로커에 닿지 못하면 발행 예외를 그대로 올린다. 행은 PENDING 그대로다.
        """
        # 1
        if command.is_expired(now):
            settle(self.device_command_repository, command.id, lambda row: row.expire(now=now))
            return False

        # 2
        if self.device_command_repository.has_newer(command):
            settle(
                self.device_command_repository, command.id, lambda row: row.fail(SUPERSEDED_REASON, now=now)
            )
            return False

        # 3
        node = self._find_node(command.node_id, targets)
        hub_id = target_hub_id(command, node)
        hub = self._find_hub(hub_id, targets)
        if hub is None:
            settle(self.device_command_repository, command.id, lambda row: row.fail(HUB_GONE_REASON, now=now))
            return False
        if route_changed(command, node):
            settle(
                self.device_command_repository,
                command.id,
                lambda row: row.fail(ROUTE_CHANGED_REASON, now=now),
            )
            return False

        # 4
        # HACK **화이트리스트도 명령이라 원래는 `commands` 봉투의 한 건으로 나가야 맞다** —
        #   지금 펌웨어 계약은 같은 토픽에서 봉투를 가른다(`whitelist` 객체 한 건, `commands`
        #   와 한 메시지에 있으면 전체 거절). 그래서 여기서 종류를 보고 `send_whitelist` 로
        #   보내고, 확정도 ACK 가 아니라 상태 보고의 revision 으로 따로 받는다
        #   (`CommandAckService.process_whitelist_report`).
        #   **지금 두는 이유**: 하나로 합치려면 펌웨어 계약부터 바뀌어야 한다. 명령 계약을
        #   타입으로 세우는 판(`device_command.py` 의 payload HACK)에서 함께 본다.
        if command.command_type is CommandType.SET_WHITELIST:
            await self.command_service.send_whitelist(hub.mac_address, command)
        else:
            wire_command = command.to_command(node_mac=node.mac_address if node else None)
            await self.command_service.send_command(hub.mac_address, [wire_command])

        # 5
        if mark_sent:
            settle(self.device_command_repository, command.id, lambda row: row.mark_sent(now=now))
        return True

    def _find_node(self, node_id: UUID | None, targets: PreloadedTargets | None) -> Node | None:
        if node_id is None:
            return None
        if targets is not None:
            return targets.node(node_id)
        return self.node_repository.find(node_id)

    def _find_hub(self, hub_id: UUID | None, targets: PreloadedTargets | None) -> Hub | None:
        if hub_id is None:
            return None
        if targets is not None:
            return targets.hub(hub_id)
        return self.hub_repository.find(store_id=ANY_STORE, hub_id=hub_id)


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
