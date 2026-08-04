"""노드 IR 프로토콜 설정 유스케이스."""

from app.core.application.device.command_audit import emit_command_audit
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.services.device.node_config_service import NodeConfigService
from app.core.domain.services.device.command_service import CommandService


class SetProtocolUsecase:
    """IR 프로토콜 설정 유즈케이스.

    지원 목록 판정의 정본은 `Aircon.decode_type_for` 이고 여기서 하지 않는다.

    NOTE **화면이 살아 있다.** 대시보드 `/stores/{id}/devices` 에 이 명령을 쏘는 패널이
    마운트돼 있다(`set-interval-panel`·`set-protocol-panel`). 다만 프로덕션 호출은 최근
    11일 0건이다(2026-08-04) — 길이 없는 게 아니라 최근 안 밟힌 것이다.
    """

    def __init__(
        self,
        node_config_service: NodeConfigService,
        command_service: CommandService,
    ):
        self._node_config_service = node_config_service
        self._command_service = command_service

    async def execute(self, admin: DashboardSession, hub_id: str, mac_address: str, protocol: str) -> dict:
        # 1. 빌드 — 목록 밖 프로토콜이면 여기서 거절된다(판정은 에어컨이 진다).
        cmd = self._node_config_service.build_set_protocol(mac_address, protocol)
        # 2. 발행. hub_id는 UUID·MAC 둘 다 가능(해석은 send_command 계약).
        await self._command_service.send_command(hub_id, [cmd])
        # 3. 감사 — cmd_id 는 발행 뒤에야 채번돼 있다.
        emit_command_audit(
            event="node_protocol_commanded",
            message="노드 IR 프로토콜 설정 명령",
            admin=admin,
            hub_id=hub_id,
            cmd_id=cmd.cmd_id,
            node_mac=mac_address,
        )
        return {"cmd_id": cmd.cmd_id}
