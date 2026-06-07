from app.core.domain.services.node_config_service import NodeConfigService
from app.core.domain.services.command_service import CommandService

class SetProtocolUsecase:
    def __init__(self, node_config_service: NodeConfigService, command_service: CommandService):
        self._config = node_config_service
        self._command = command_service

    def execute(self, hub_id: str, mac_address: str, protocol: str) -> dict:
        cmd = self._config.build_set_protocol(mac_address, protocol)
        cmd_id = self._command.send_command(hub_id, [cmd])
        return {"cmd_id": cmd_id}
