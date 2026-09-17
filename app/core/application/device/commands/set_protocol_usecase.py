"""application · Usecase — 노드의 IR 프로토콜을 설정한다."""

from app.core.application.device.command_audit import emit_command_audit
from app.core.application.device.result.command_issued_result import CommandIssuedResult
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.services.device.node_config_service import NodeConfigService
from app.core.domain.services.device.command_service import CommandService
from app.core.domain.services.device.node_service import NodeService


class SetProtocolUsecase:
    """IR 프로토콜 설정 유즈케이스.

    지원 목록 판정의 정본은 `Aircon.decode_type_for` 이고 여기서 하지 않는다.
    """

    def __init__(
        self,
        command_service: CommandService,
        node_service: NodeService,
        node_config_service: NodeConfigService,
    ):
        self.command_service = command_service
        # 명령을 **보내기 전에** 대상이 실재하는지 묻는 문. 이게 없으면 경로의 MAC 이
        # 아무 검증 없이 `Command.target` 으로 나간다.
        self.node_service = node_service
        self.node_config_service = node_config_service

    async def execute(
        self, admin: DashboardSession, hub_id: str, mac_address: str, protocol: str
    ) -> CommandIssuedResult:
        """노드의 IR 프로토콜을 바꾸는 명령을 발행한다.

        1. 그 허브에 실제로 붙어 있는 노드인지 확인한다(`NodeService`).
        2. 명령을 빌드한다 — 지원 목록 밖이면 여기서 거절된다(판정은 `Aircon` 이 진다).
        3. 허브로 발행한다(`CommandService`). 여기서 `cmd_id` 가 채번된다.
        4. 누가 무엇에 보냈는지 감사로 남긴다.

        1이 3보다 먼저인 것이 계약이다 — 뒤집으면 거절이 "이미 보낸 뒤" 가 된다.

        Args:
            admin: 명령하는 관리자. `member_id` 가 감사에 실린다.
            hub_id: 허브 식별자. UUID·MAC 둘 다 받는다.
            mac_address: 겨냥할 노드 MAC.
            protocol: 새 IR 프로토콜 이름. 지원 목록은 `GET /protocols` 가 준다.

        Returns:
            발행된 명령의 `cmd_id`.

        Raises:
            AppException: 허브가 없거나 매장 미할당이면 HUB_NOT_FOUND, 노드가 없으면
                NODE_NOT_FOUND, 다른 허브 것이면 NODE_NOT_CONNECTED,
                목록 밖 프로토콜이면 에어컨이 거절한다.
        """
        # 1 대상 확인 — **발행보다 먼저**여야 거절이 "이미 보낸 뒤" 가 되지 않는다.
        self.node_service.resolve_node_on_hub(mac_address=mac_address, hub_id=hub_id)

        # 2 빌드 — 목록 밖 프로토콜이면 여기서 거절된다(판정은 에어컨이 진다).
        cmd = self.node_config_service.build_set_protocol(mac_address, protocol)

        # 3 발행. hub_id 는 UUID·MAC 둘 다 가능(해석은 send_command 계약).
        await self.command_service.send_command(hub_id, [cmd])

        # 4 감사 — cmd_id 는 발행 뒤에야 채번돼 있다.
        emit_command_audit(
            event="node_protocol_commanded",
            message="노드 IR 프로토콜 설정 명령",
            admin=admin,
            hub_id=hub_id,
            cmd_id=cmd.cmd_id,
            node_mac=mac_address,
        )
        return CommandIssuedResult.of(cmd)
