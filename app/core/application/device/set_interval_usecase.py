#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/device]
# 왜 이 레이어인가: 센서 보고 주기 설정이라는 하나의 유스케이스를 완성하려고
#   도메인 서비스(주기 검증·커맨드 빌드)와 hub 해석·발행을 '조율'만 한다.
#   자기 비즈니스 규칙(범위 검증 등)은 안 가지고 도메인 서비스에 위임하며,
#   직접 I/O 하지 않고 command_service를 통해 발행을 흘려보내는 조정자.
# 의존 규칙: application → ports·domain만. adapters·fastapi·mqtt 라이브러리 직접 import 금지.
# 경계 점검: ✅ import는 domain.services(3종)와 같은 application 계층의 _hub_resolver뿐 —
#   어댑터/인프라 직접 참조 없음. send_command의 실제 MQTT는 주입된 서비스 뒤에 숨어 조율만 함.
#═══════════════════════════════════════════════════════
"""센서 보고 주기 설정 유스케이스.

목적: 노드의 센서 보고 주기를 안전 범위 내에서 변경하는 단일 유스케이스 조율.
핵심 책임: 주기 검증·커맨드 빌드(도메인 위임) → hub 식별자 해석 → 커맨드 발행 → 추적 id 반환.
주요 협력자:
    - NodeConfigService (domain): interval_sec 범위 검증 + SET_INTERVAL 커맨드 빌드
    - HubService (domain) + resolve_hub_mac (application 헬퍼): hub_id(UUID) → 허브 MAC 해석
    - CommandService (domain): 허브 경유 BLE 커맨드를 MQTT로 발행하고 cmd_id 채번
"""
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
