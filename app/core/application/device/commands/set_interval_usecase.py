"""센서 보고 주기 설정 유스케이스."""

from app.core.domain.services.device.node_config_service import NodeConfigService
from app.core.domain.services.device.command_service import CommandService


class SetIntervalUsecase:
    """센서 보고 주기 설정 유즈케이스.

    실행 흐름:
        1. interval_sec 범위 검증 (5~3600초) + SET_INTERVAL 커맨드 빌드
        2. 허브 경유 BLE로 노드에 커맨드 발행 (MQTT)
        3. cmd_id 반환 (비동기 결과 추적용)
    """

    def __init__(
        self,
        node_config_service: NodeConfigService,
        command_service: CommandService,
    ):
        self._node_config_service = node_config_service
        self._command_service = command_service

    async def execute(self, hub_id: str, mac_address: str, interval_sec: int) -> dict:
        cmd = self._node_config_service.build_set_interval(mac_address, interval_sec)
        # 2. 발행 → 추적용 cmd_id 반환. hub_id는 UUID·MAC 둘 다 가능(해석은 send_command 계약).
        await self._command_service.send_command(hub_id, [cmd])
        return {"cmd_id": cmd.cmd_id}
