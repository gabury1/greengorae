#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/device]
# 왜 이 레이어인가: "허브 상태를 요청한다"는 하나의 유스케이스를 조율만 한다.
#   자기 비즈니스 규칙(어떤 조건에 상태를 물을지 등)은 없고, 직접 I/O도 하지 않는다.
#   Command(도메인 값)를 만들어 CommandService(발행 협력자)에 넘겨 실행을 위임할 뿐이다.
# 의존 규칙: application → (ports·domain)만. 어댑터·FastAPI·MQTT 구현체 직접 import 금지.
# 경계 점검: ✅ import는 ports.models(계약)와 domain.services 두 개뿐 —
#   구체 인프라(MQTT/HTTP 클라이언트)를 직접 참조하지 않고 발행을 협력자에게 위임하므로 안→바깥 화살표 없음.
#═══════════════════════════════════════════════════════
"""허브 상태 조회 유스케이스.

목적: 특정 hub_id에 HUB_STATUS 명령을 실어 보내 허브의 현재 상태 보고를 유도한다.
핵심 책임: HUB_STATUS Command 한 건을 구성하고 발행을 위임하는 얇은 조율.
주요 협력자:
  - ports.models.Command : 발행할 명령의 값객체(계약)
  - domain.services.CommandService : 명령 발행 협력자(실제 전송 경로는 이 뒤 어댑터가 담당)
"""

from app.core.ports.models import Command
from app.core.domain.services import CommandService


class HubStatusUsecase:
    """허브 상태 조회 유스케이스. HUB_STATUS 명령을 발행하여 허브의 현재 상태를 요청한다."""

    def __init__(self, command_service: CommandService):
        self.command_service = command_service

    async def execute(self, hub_id: str):
        """허브에 HUB_STATUS 명령을 전송한다."""
        # target=""·payload={}: 상태 조회는 특정 에어컨/노드를 겨냥하지 않는 허브 전역 질의라
        # 대상과 페이로드가 비어 있음(단순 "지금 상태 보고해" 신호).
        await self.command_service.send_command(
            hub_id, [Command(target="", type="HUB_STATUS", payload={})]
        )
