"""센서 보고 주기 설정 유스케이스."""

from app.core.application.device.command_audit import emit_command_audit
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.services.device.node_config_service import NodeConfigService
from app.core.domain.services.device.command_service import CommandService


class SetIntervalUsecase:
    """센서 보고 주기 설정 유즈케이스.

    범위 판정(5~3600초)의 정본은 `Node.REPORT_INTERVAL_LIMITS` 이고 여기서 하지 않는다.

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

    async def execute(
        self, admin: DashboardSession, hub_id: str, mac_address: str, interval_sec: int
    ) -> dict:
        # 1. 빌드 — 범위 밖이면 여기서 거절된다(판정은 엔티티가 진다).
        cmd = self._node_config_service.build_set_interval(mac_address, interval_sec)
        # 2. 발행. hub_id는 UUID·MAC 둘 다 가능(해석은 send_command 계약).
        await self._command_service.send_command(hub_id, [cmd])
        # 3. 감사 — cmd_id 는 발행 뒤에야 채번돼 있다.
        emit_command_audit(
            event="node_interval_commanded",
            message="노드 보고 주기 변경 명령",
            admin=admin,
            hub_id=hub_id,
            cmd_id=cmd.cmd_id,
            node_mac=mac_address,
        )
        return {"cmd_id": cmd.cmd_id}
