#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/device]
# 왜 이 레이어인가: "노드 통신 경로가 살아있는지 TEST 명령으로 확인한다"는 단일 유스케이스를
#   조율만 한다. Command(값객체)를 조립해 command_service에 위임할 뿐, 온도/제어 같은
#   자기 비즈니스 규칙을 갖지 않고 직접 I/O(MQTT/HTTP)도 하지 않는다 — 실제 전송은 주입받은
#   협력자 뒤에 숨는다. 이게 driving 어댑터와 도메인 사이 조정자의 전형적 모습.
# 의존 규칙: application → ports·domain 방향만. adapters/fastapi/sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import는 ports.models(Command 계약), domain.services(CommandService)뿐 —
#   어댑터·프레임워크 참조 0, 전송은 send_command 포트-지향 협력자 경유라 방향이 안→바깥 준수.
#═══════════════════════════════════════════════════════
"""장치 E2E 테스트 유스케이스.

목적: 특정 허브 하위 대상 노드에 TEST 명령을 흘려보내, 서버→허브→노드 통신 경로가
실제로 뚫려 있는지 검증하는 진단용 유스케이스.
핵심 책임: TEST 타입 Command 조립 + 전송 위임(비즈니스 판정 없음).
주요 협력자:
  - ports.models.Command — 전송 명령 값객체(계약)
  - domain.services.CommandService — 명령 발행을 담당하는 협력자(send_command)
"""
from app.core.ports.models import Command
from app.core.domain.services import CommandService


class TestUsecase:
    """E2E 테스트 유스케이스. 대상 노드에 TEST 명령을 보내 통신 경로를 검증한다."""

    def __init__(self, command_service: CommandService):
        self.command_service = command_service

    async def execute(self, hub_id: str, target: str, led: bool = False):
        """TEST 명령을 전송한다. led=True이면 노드 LED가 깜빡인다."""
        # payload.led: 육안 확인용 신호. 현장에서 "어느 노드가 응답했나"를 눈으로 짚으려는 옵션.
        cmd = Command(target=target, type="TEST", payload={"led": led})
        # 리스트로 감싸 전송 — send_command는 배치(다건) 계약이라 단건도 [cmd]로 넘긴다.
        await self.command_service.send_command(hub_id, [cmd])
        return cmd
