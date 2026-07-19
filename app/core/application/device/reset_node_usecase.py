#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/device]
# 왜 이 레이어인가: 노드 하드 리셋이라는 하나의 유스케이스를 완성하려고 도메인 서비스들
#   (NodeConfigService=커맨드 빌드, CommandService=발행, HubService=허브 조회)을 순서대로
#   조율한다. 자기 비즈니스 규칙(리셋 커맨드 포맷·발행 방식)은 서비스에 위임하고, 여기선
#   "빌드→허브MAC해석→발행→cmd_id반환" 흐름만 엮는다. 규칙 없이 조정만 = 유스케이스.
# 의존 규칙: application → (ports·domain)만. adapters/fastapi/sqlalchemy 직접 import 금지,
#   외부 I/O(MQTT 등)는 반드시 도메인 서비스/포트 경유.
# 경계 점검: ✅ import는 domain.services 3종 + 같은 application 패키지의 _hub_resolver 헬퍼뿐.
#   어댑터·프레임워크·인프라를 직접 참조하지 않고, MQTT 발행도 CommandService를 통해 간접
#   호출하므로 바깥→안 화살표를 위반하지 않는다.
#═══════════════════════════════════════════════════════
"""노드 하드 리셋 유스케이스.

목적: 특정 허브 아래 붙은 노드에 BLE 리셋 명령을 MQTT로 내려보낸다.
핵심 책임: 리셋 커맨드 빌드 → 허브 식별자 해석 → 발행 → 추적용 cmd_id 반환의 순서 조율.
협력자:
    - NodeConfigService (domain): 노드 MAC을 타깃으로 하는 RESET 커맨드 객체 생성.
    - HubService (domain): hub_id(UUID 등)를 실제 허브 MAC으로 해석하는 데 사용.
    - CommandService (domain): 허브 MQTT 토픽으로 커맨드 발행 + cmd_id 채번.
    - _hub_resolver.resolve_hub_mac (application 헬퍼): UUID→MAC 변환 로직 캡슐화.
"""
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
