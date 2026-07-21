"""센서 보고 주기 설정 유스케이스."""
from app.core.domain.services.node_config_service import NodeConfigService
from app.core.domain.services.command_service import CommandService
from app.core.domain.services.hub_service import HubService
from app.core.application.device._hub_resolver import resolve_hub_mac

class SetIntervalUsecase:
    """센서 보고 주기 설정 유즈케이스.

    실행 흐름:
        1. interval_sec 범위 검증 (5~3600초) + SET_INTERVAL 커맨드 빌드
        2. 허브 경유 BLE로 노드에 커맨드 발행 (MQTT)
        3. cmd_id 반환 (비동기 결과 추적용)
    """

    def __init__(self, node_config_service: NodeConfigService, command_service: CommandService,
                 hub_service: HubService):
        self._config = node_config_service
        self._command = command_service
        self._hub_service = hub_service

    async def execute(self, hub_id: str, mac_address: str, interval_sec: int) -> dict:
        # 1. 주기 범위 검증 + 커맨드 빌드
        cmd = self._config.build_set_interval(mac_address, interval_sec)
        # 2. hub 식별자(UUID→MAC) 해석 후 MQTT 발행 — UUID 토픽은 허브가 구독 안 함
        hub_mac = resolve_hub_mac(self._hub_service, hub_id)
        await self._command.send_command(hub_mac, [cmd])
        # 3. 추적용 cmd_id 반환 (send_command가 cmd에 채번)
        return {"cmd_id": cmd.cmd_id}
