"""application · Usecase — 센서 보고 주기를 설정한다."""

from app.core.application.device.command_audit import emit_command_audit
from app.core.application.device.result.command_issued_result import CommandIssuedResult
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.services.device.node_config_service import NodeConfigService
from app.core.domain.services.device.command_service import CommandService
from app.core.domain.services.device.node_service import NodeService


class SetIntervalUsecase:
    """센서 보고 주기 설정 유즈케이스.

    범위 판정(5~3600초)의 정본은 `Node.REPORT_INTERVAL_LIMITS` 이고 여기서 하지 않는다.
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
        self, admin: DashboardSession, hub_id: str, mac_address: str, interval_sec: int
    ) -> CommandIssuedResult:
        """노드의 센서 보고 주기를 바꾸는 명령을 발행한다.

        1. 그 허브에 실제로 붙어 있는 노드인지 확인한다(`NodeService`).
        2. 명령을 빌드한다 — 범위 밖이면 여기서 거절된다(판정은 `Node` 가 진다).
        3. 허브로 발행한다(`CommandService`). 여기서 `cmd_id` 가 채번된다.
        4. 누가 무엇에 보냈는지 감사로 남긴다.

        1이 3보다 먼저인 것이 계약이다 — 뒤집으면 거절이 "이미 보낸 뒤" 가 된다.

        Args:
            admin: 명령하는 관리자. `member_id` 가 감사에 실린다.
            hub_id: 허브 식별자. UUID·MAC 둘 다 받는다(해석은 `send_command` 계약).
            mac_address: 겨냥할 노드 MAC.
            interval_sec: 새 보고 주기.

        Returns:
            발행된 명령의 `cmd_id`. ACK 가 이 값으로 돌아온다.

        Raises:
            AppException: 허브가 없거나 매장 미할당이면 HUB_NOT_FOUND, 노드가 없으면
                NODE_NOT_FOUND, 다른 허브 것이면 NODE_NOT_CONNECTED,
                주기가 범위 밖이면 엔티티가 거절한다.
        """
        # 1 대상 확인 — **발행보다 먼저**여야 거절이 "이미 보낸 뒤" 가 되지 않는다.
        self.node_service.resolve_node_on_hub(mac_address=mac_address, hub_id=hub_id)

        # 2 빌드 — 범위 밖이면 여기서 거절된다(판정은 엔티티가 진다).
        cmd = self.node_config_service.build_set_interval(mac_address, interval_sec)

        # 3 발행. hub_id 는 UUID·MAC 둘 다 가능(해석은 send_command 계약).
        await self.command_service.send_command(hub_id, [cmd])

        # 4 감사 — cmd_id 는 발행 뒤에야 채번돼 있다.
        emit_command_audit(
            event="node_interval_commanded",
            message="노드 보고 주기 변경 명령",
            admin=admin,
            hub_id=hub_id,
            cmd_id=cmd.cmd_id,
            node_mac=mac_address,
        )
        return CommandIssuedResult.of(cmd)
