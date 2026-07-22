"""허브 하드 리셋 유스케이스."""

from app.core.domain.services.device.node_config_service import NodeConfigService
from app.core.domain.services.device.command_service import CommandService
from app.core.domain.services.device.hub_service import HubService


class ResetHubUsecase:
    """허브 하드 리셋 유즈케이스.

    실행 흐름:
        1. HUB_RESET 커맨드 빌드 (target: 허브 자체)
        2. MQTT로 허브에 리셋 명령 직접 발행
        3. cmd_id 반환 (비동기 결과 추적용)
    """

    def __init__(
        self,
        node_config_service: NodeConfigService,
        command_service: CommandService,
        hub_service: HubService,
    ):
        # 세 도메인 서비스를 생성자 주입 — 유스케이스는 구체 구현이 아닌 협력자만 받아 조율에 집중
        self._node_config_service = node_config_service
        self._command_service = command_service
        self._hub_service = hub_service

    async def execute(self, hub_id: str) -> dict:
        # 커맨드 target·MQTT 토픽 둘 다 MAC 기준 — build_hub_reset도 MAC을 받으므로 먼저 해석한다.
        hub_mac = self._hub_service.resolve_mac(hub_id)
        cmd = self._node_config_service.build_hub_reset(hub_mac)
        # 발행 → 추적용 cmd_id 반환. 위에서 이미 해석한 MAC을 그대로 넘긴다(재해석은 no-op).
        await self._command_service.send_command(hub_mac, [cmd])
        return {"cmd_id": cmd.cmd_id}
