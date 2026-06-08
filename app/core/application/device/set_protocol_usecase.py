from app.core.domain.services.node_config_service import NodeConfigService
from app.core.domain.services.command_service import CommandService

class SetProtocolUsecase:
    """IR 프로토콜 설정 유즈케이스.

    실행 흐름:
        1. 프로토콜 유효성 검증 + SET_PROTOCOL 커맨드 빌드
        2. 허브 경유 BLE로 노드에 커맨드 발행 (MQTT)
        3. cmd_id 반환 (비동기 결과 추적용)
    """

    def __init__(self, node_config_service: NodeConfigService, command_service: CommandService):
        self._config = node_config_service
        self._command = command_service

    def execute(self, hub_id: str, mac_address: str, protocol: str) -> dict:
        # 1. 프로토콜 검증 + 커맨드 빌드
        cmd = self._config.build_set_protocol(mac_address, protocol)
        # 2. MQTT로 허브에 커맨드 발행
        cmd_id = self._command.send_command(hub_id, [cmd])
        # 3. 추적용 cmd_id 반환
        return {"cmd_id": cmd_id}
