"""application · Usecase — 노드를 하드 리셋하는 명령을 발행한다.

목적: 되돌릴 수 없는 물리 동작이라 누가 시켰는지를 반드시 남긴다.
핵심 책임: 없음 — 리셋 명령의 어휘는 `NodeConfigService` 가, 발행은 `CommandService` 가 진다.
주요 협력자: `NodeConfigService`(명령 빌드) · `CommandService`(발행).
"""

from app.core.application.device.command_audit import emit_command_audit
from app.core.application.device.result.command_issued_result import CommandIssuedResult
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.services.device.node_config_service import NodeConfigService
from app.core.domain.services.device.command_service import CommandService


class ResetNodeUsecase:
    """노드 하드 리셋 유즈케이스.

    되돌릴 수 없는 물리 동작이라 **누가 시켰는지를 남긴다** — 그것이 이 경로가 전역
    API 키가 아니라 관리자 세션으로 닫힌 이유다.

    NOTE **부르는 데가 없다.** 대시보드 레포에 이 경로를 치는 코드도, 브라우저가 지나갈
    Next 프록시 route(`app/api/devices/…`)도 없다(2026-08-04 전수). 프로덕션 호출도 최근
    11일 0건. 근거와 다시 재는 법은 `adapters/inbound/device_router.py` docstring 에 있다.
    """

    def __init__(
        self,
        node_config_service: NodeConfigService,
        command_service: CommandService,
    ):
        self.node_config_service = node_config_service
        self.command_service = command_service

    async def execute(
        self, admin: DashboardSession, hub_id: str, mac_address: str
    ) -> CommandIssuedResult:
        """노드를 하드 리셋하는 명령을 발행한다.

        1. 리셋 명령을 빌드한다 — 어휘의 정본은 `NodeConfigService` 가 진다.
        2. 허브로 발행한다. 여기서 `cmd_id` 가 채번된다.
        3. 누가 무엇을 리셋했는지 감사로 남긴다.

        NOTE 대상이 그 허브 것인지 **묻지 않는다.** 형제인 `SetInterval`·`SetProtocol`
           에는 그 문(`resolve_node_on_hub`)이 있다. 여기 없는 것은 호출 0건이라 손대지
           않은 결과이고, 살릴 때 함께 다는 몫이다([[백로그]] J).

        Args:
            admin: 명령하는 관리자. `member_id` 가 감사에 실린다.
            hub_id: 허브 식별자. UUID·MAC 둘 다 받는다.
            mac_address: 리셋할 노드 MAC.

        Returns:
            발행된 명령의 `cmd_id`.
        """
        # 1 무엇을 보낼지 — 어휘의 정본은 도메인 서비스가 진다.
        cmd = self.node_config_service.build_reset(mac_address)

        # 2 발행. hub_id 는 UUID·MAC 둘 다 가능(해석은 send_command 계약).
        await self.command_service.send_command(hub_id, [cmd])

        # 3 감사. **발행 뒤여야 한다** — cmd_id 채번이 send_command 안에서 일어나고,
        #   실패하면 여기 못 오므로 "보냈다" 의 진실성도 함께 지켜진다.
        emit_command_audit(
            event="node_reset_commanded",
            message="노드 리셋 명령",
            admin=admin,
            hub_id=hub_id,
            cmd_id=cmd.cmd_id,
            node_mac=mac_address,
        )
        return CommandIssuedResult.of(cmd)
