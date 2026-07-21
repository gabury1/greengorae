"""허브 하드 리셋 유스케이스."""

from app.core.domain.services.node_config_service import NodeConfigService
from app.core.domain.services.command_service import CommandService
from app.core.domain.services.hub_service import HubService
from app.core.application.device._hub_resolver import resolve_hub_mac

class ResetHubUsecase:
    """허브 하드 리셋 유즈케이스.

    실행 흐름:
        1. HUB_RESET 커맨드 빌드 (target: 허브 자체)
        2. MQTT로 허브에 리셋 명령 직접 발행
        3. cmd_id 반환 (비동기 결과 추적용)
    """

    def __init__(self, node_config_service: NodeConfigService, command_service: CommandService,
                 hub_service: HubService):
        # 세 도메인 서비스를 생성자 주입 — 유스케이스는 구체 구현이 아닌 협력자만 받아 조율에 집중
        self._config = node_config_service
        self._command = command_service
        self._hub_service = hub_service

    async def execute(self, hub_id: str) -> dict:
        # 1. hub 식별자(UUID→MAC) 해석 — 커맨드 target·MQTT 토픽 둘 다 MAC 기준이라 여기서 한 번에 변환
        hub_mac = resolve_hub_mac(self._hub_service, hub_id)
        cmd = self._config.build_hub_reset(hub_mac)
        # 2. MQTT로 허브에 리셋 명령 발행
        await self._command.send_command(hub_mac, [cmd])
        # 3. 추적용 cmd_id 반환 (send_command가 cmd에 채번) — 리셋은 비동기라 응답 대신 추적키만 돌려줌
        return {"cmd_id": cmd.cmd_id}
