"""application · Usecase — 허브 · 노드 설정 명령 한 건을 접수한다. 설정 여섯이 모두 이 길로 간다."""

from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, DeviceErrorCode
from app.core.application.device.command_audit import emit_command_audit
from app.core.application.device.result.command_issued_result import CommandIssuedResult
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums.command_source import CommandSource
from app.core.domain.models.device.enums.command_type import CommandType
from app.core.domain.models.device.values.device_setting import DeviceSetting
from app.core.domain.services.device.command_dispatch_service import CommandDispatchService
from app.core.domain.services.device.hub_service import HubService
from app.core.domain.services.device.node_service import NodeService
from app.core.domain.services.device.command_number_service import CommandNumberService

# 설정 종류마다 남길 감사 이벤트와 문구.
AUDIT_EVENTS: dict[CommandType, tuple[str, str]] = {
    CommandType.SET_INTERVAL: ("node_interval_commanded", "노드 보고 주기 변경 명령"),
    CommandType.SET_PROTOCOL: ("node_protocol_commanded", "노드 IR 프로토콜 설정 명령"),
    CommandType.TEST: ("node_test_commanded", "노드 통신 테스트 명령"),
    CommandType.NODE_RESET: ("node_reset_commanded", "노드 리셋 명령"),
    CommandType.HUB_RESTART: ("hub_reset_commanded", "허브 재시작 명령"),
    CommandType.HUB_STATUS: ("hub_status_commanded", "허브 상태 보고 요청"),
}


class SendDeviceSettingUsecase:
    """설정 명령을 기록하고 제어 워커에게 넘긴다. 무엇을 보낼지는 설정 Vo 가 안다."""

    def __init__(
        self,
        *,
        hub_service: HubService,
        node_service: NodeService,
        command_number_service: CommandNumberService,
        command_dispatch_service: CommandDispatchService,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.hub_service = hub_service
        # 명령을 기록하기 전에 대상 노드가 그 허브 것인지 묻는 문. 없으면 경로의 MAC 이 검증 없이 나간다.
        self.node_service = node_service
        self.command_number_service = command_number_service
        self.command_dispatch_service = command_dispatch_service
        self.clock = clock

    async def execute(
        self, admin: DashboardSession, hub_id: UUID, setting: DeviceSetting
    ) -> CommandIssuedResult:
        """설정 명령 한 건을 접수한다.

        1. 허브를 찾는다. 노드 대상이면 그 노드가 그 허브에 붙어 있는지 확인한다
        2. 본문을 만든다. 값이 허용 범위 밖이면 여기서 거절된다(판정은 정본 엔티티가 진다)
        3. 허브별 번호를 받아 명령 행을 만든다
        4. 기록하고 제어 워커에게 넘긴다(`CommandDispatchService`)
        5. 누가 무엇을 시켰는지 감사로 남긴다

        1 · 2 가 3 · 4 보다 먼저인 것이 계약이다. 뒤집으면 거절이 「이미 기록한 뒤」가 된다.

        Args:
            admin: 명령하는 관리자. `member_id` 가 행과 감사에 실린다.
            hub_id: 허브 UUID.
            setting: 보낼 설정.

        Returns:
            접수한 명령의 번호. ACK 가 이 값으로 돌아온다.

        Raises:
            AppException: 허브가 없으면 HUB_NOT_FOUND, 노드가 없으면 NODE_NOT_FOUND, 다른 허브의
                노드면 NODE_NOT_CONNECTED, 값이 범위 밖이면 정본 엔티티가 거절한다.
        """
        # 1
        hub = self.hub_service.get_by_id(hub_id)
        if hub is None:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
        node = (
            self.node_service.resolve_node_on_hub(mac_address=setting.node_mac, hub_id=str(hub_id))
            if setting.node_mac is not None
            else None
        )

        # 2
        payload = setting.payload()

        # 3
        command = DeviceCommand.issue(
            command_type=setting.command_type,
            payload=payload,
            source=CommandSource.MANUAL,
            now=self.clock(),
            node_id=node.id if node is not None else None,
            hub_id=hub.id,
            member_id=UUID(admin.member_id),
            store_id=hub.store_id,
            cmd_id=self.command_number_service.next(hub_mac=hub.mac_address),
            hub_mac=hub.mac_address,
        )

        # 4
        stored = await self.command_dispatch_service.dispatch(command)

        # 5
        event, message = AUDIT_EVENTS[setting.command_type]
        emit_command_audit(
            event=event,
            message=message,
            admin=admin,
            hub_id=hub.mac_address,
            cmd_id=stored.cmd_id,
            node_mac=setting.node_mac,
        )
        return CommandIssuedResult.of(stored)
