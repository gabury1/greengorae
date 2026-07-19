#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/device]
# 왜 이 레이어인가: 허브 하드 리셋이라는 하나의 유스케이스를, 도메인 서비스들(설정 빌드→커맨드 발행)과
#   MAC 해석 헬퍼를 순서대로 '조율'하기만 한다. 자체 비즈니스 규칙(어떤 커맨드를 어떻게 만드는지·어떻게
#   발행하는지)은 갖지 않고 전부 도메인 서비스에 위임하며, I/O도 직접 하지 않고 CommandService를 거친다.
#   그래서 driving측(HTTP 등)과 도메인 사이의 조정자 = 유스케이스다.
# 의존 규칙: application → (ports · domain)만. adapters·fastapi·mqtt·db 직접 import 금지.
# 경계 점검: ✅ import는 domain.services 3종과 같은 application 레이어의 _hub_resolver 헬퍼뿐 —
#   어댑터/프레임워크/인프라를 직접 참조하지 않는다. 실제 MQTT 발행은 CommandService.send_command
#   뒤에 숨어 있어 이 파일은 구체 인프라를 모른다(안→바깥 방향 보존).
#═══════════════════════════════════════════════════════
"""허브 하드 리셋 유스케이스.

목적: 특정 허브에 HUB_RESET 커맨드를 만들어 MQTT로 발행하고, 추적용 cmd_id를 돌려준다.
핵심 책임: 식별자 해석 → 리셋 커맨드 빌드 → 발행의 3단계 조율(오케스트레이션)만 담당.
협력자:
  - HubService       : hub_id(UUID) → hub_mac 해석의 조회원(_hub_resolver 경유)
  - NodeConfigService: build_hub_reset로 HUB_RESET 커맨드 객체 생성(도메인 규칙)
  - CommandService   : send_command으로 커맨드를 실제 전송 + cmd_id 채번
"""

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
