"""센서 보고 주기 설정 유스케이스."""

from app.core.domain.services.device.node_config_service import NodeConfigService
from app.core.domain.services.device.command_service import CommandService
from app.core.domain.services.device.hub_service import HubService
from app.core.application.device.helpers.hub import dispatch_to_hub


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
        hub_service: HubService,
    ):
        self._config = node_config_service
        self._command = command_service
        self._hub_service = hub_service

    async def execute(self, hub_id: str, mac_address: str, interval_sec: int) -> dict:
        # 1. 주기 범위 검증 + 커맨드 빌드
        cmd = self._config.build_set_interval(mac_address, interval_sec)
        # 2. hub 식별자(UUID→MAC) 해석 후 발행 → cmd_id 반환 (허브는 자기 MAC 토픽만 구독)
        return await dispatch_to_hub(self._command, self._hub_service, hub_id, cmd)
