from app.core.domain.services.node_config_service import NodeConfigService
from app.core.domain.services.command_service import CommandService

class ResetHubUsecase:
    """허브 하드 리셋 유즈케이스.

    실행 흐름:
        1. HUB_RESET 커맨드 빌드 (target: 허브 자체)
        2. MQTT로 허브에 리셋 명령 직접 발행
        3. cmd_id 반환 (비동기 결과 추적용)
    """

    def __init__(self, node_config_service: NodeConfigService, command_service: CommandService):
        self._config = node_config_service
        self._command = command_service

    def execute(self, hub_id: str) -> dict:
        # 1. HUB_RESET 커맨드 빌드
        cmd = self._config.build_hub_reset(hub_id)
        # 2. MQTT로 허브에 리셋 명령 발행
        cmd_id = self._command.send_command(hub_id, [cmd])
        # 3. 추적용 cmd_id 반환
        return {"cmd_id": cmd_id}
