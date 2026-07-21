"""노드 하드 리셋 유스케이스."""
from app.core.domain.services.node_config_service import NodeConfigService
from app.core.domain.services.command_service import CommandService
from app.core.domain.services.hub_service import HubService
from app.core.application.device._hub_resolver import resolve_hub_mac

class ResetNodeUsecase:
    """노드 하드 리셋 유즈케이스.

    실행 흐름:
        1. RESET 커맨드 빌드 (target: 노드 MAC)
        2. 허브 경유 BLE로 노드에 리셋 명령 발행 (MQTT)
        3. cmd_id 반환 (비동기 결과 추적용)
    """

    def __init__(self, node_config_service: NodeConfigService, command_service: CommandService,
                 hub_service: HubService):
        self._config = node_config_service
        self._command = command_service
        self._hub_service = hub_service

    async def execute(self, hub_id: str, mac_address: str) -> dict:
        # 1. RESET 커맨드 빌드
        cmd = self._config.build_reset(mac_address)
        # 2. hub 식별자(UUID→MAC) 해석 후 MQTT 발행 — UUID 토픽은 허브가 구독 안 함
        #    (허브는 자기 MAC 토픽만 구독하므로 발행 전 반드시 MAC으로 변환해야 명령이 도달)
        hub_mac = resolve_hub_mac(self._hub_service, hub_id)
        await self._command.send_command(hub_mac, [cmd])
        # 3. 추적용 cmd_id 반환 (send_command가 cmd에 채번)
        return {"cmd_id": cmd.cmd_id}
