"""노드 하드 리셋 유스케이스."""

from app.core.application.device.command_audit import emit_command_audit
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
        self._node_config_service = node_config_service
        self._command_service = command_service

    async def execute(self, admin: DashboardSession, hub_id: str, mac_address: str) -> dict:
        # 1. 무엇을 보낼지 — 어휘의 정본은 도메인 서비스가 진다.
        cmd = self._node_config_service.build_reset(mac_address)
        # 2. 발행. hub_id는 UUID·MAC 둘 다 가능(해석은 send_command 계약).
        await self._command_service.send_command(hub_id, [cmd])
        # 3. 감사. **발행 뒤여야 한다** — cmd_id 채번이 send_command 안에서 일어나고,
        #    실패하면 여기 못 오므로 "보냈다"의 진실성도 함께 지켜진다.
        emit_command_audit(
            event="node_reset_commanded",
            message="노드 리셋 명령",
            admin=admin,
            hub_id=hub_id,
            cmd_id=cmd.cmd_id,
            node_mac=mac_address,
        )
        return {"cmd_id": cmd.cmd_id}
