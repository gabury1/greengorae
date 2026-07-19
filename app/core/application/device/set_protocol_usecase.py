#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/device]
# 왜 이 레이어인가: "노드에 IR 프로토콜을 설정한다"는 하나의 유스케이스를 조율한다.
#   자기 비즈니스 규칙(프로토콜 유효성·커맨드 형식)은 도메인 서비스에 위임하고, I/O(MQTT 발행)도
#   CommandService를 통해서만 한다. 검증→hub_id 해석→발행→cmd_id 반환이라는 순서만 엮는
#   조정자 역할이라 Application이다(규칙도 인프라도 직접 소유하지 않음).
# 의존 규칙: application → (ports·domain·common)만. 어댑터/fastapi/sqlalchemy/mqtt 클라이언트 직접 import 금지.
# 경계 점검: ✅ import는 domain.services 3종과 같은 레이어의 _hub_resolver 헬퍼뿐.
#   MQTT 발행조차 CommandService(도메인 서비스, 포트 CommandPublisher 경유) 뒤에 있어
#   이 파일은 어떤 인프라 구체클래스도 직접 참조하지 않는다 — 화살표가 안으로만 향함.
#═══════════════════════════════════════════════════════
"""노드 IR 프로토콜 설정 유스케이스.

목적: FE/제어측 요청을 받아 특정 노드의 IR 송신 프로토콜을 바꾸고, 비동기 추적용 cmd_id를 돌려준다.
핵심책임: 프로토콜 검증·커맨드 빌드(도메인)와 허브 경유 발행(도메인)을 순서대로 조율하는 것뿐 —
  자체 규칙 없음, 직접 I/O 없음.
주요 협력자:
  - NodeConfigService : 프로토콜 유효성 검증 + SET_PROTOCOL 커맨드 빌드(도메인 규칙).
  - CommandService    : 허브 MAC 토픽으로 MQTT 발행 + cmd_id 채번(포트 CommandPublisher 경유).
  - HubService        : hub 식별자 조회(resolve_hub_mac 헬퍼가 이걸 통해 UUID→MAC 해석).
"""
from app.core.domain.services.node_config_service import NodeConfigService
from app.core.domain.services.command_service import CommandService
from app.core.domain.services.hub_service import HubService
from app.core.application.device._hub_resolver import resolve_hub_mac

class SetProtocolUsecase:
    """IR 프로토콜 설정 유즈케이스.

    실행 흐름:
        1. 프로토콜 유효성 검증 + SET_PROTOCOL 커맨드 빌드
        2. 허브 경유 BLE로 노드에 커맨드 발행 (MQTT)
        3. cmd_id 반환 (비동기 결과 추적용)
    """

    def __init__(self, node_config_service: NodeConfigService, command_service: CommandService,
                 hub_service: HubService):
        self._config = node_config_service
        self._command = command_service
        self._hub_service = hub_service

    async def execute(self, hub_id: str, mac_address: str, protocol: str) -> dict:
        # 1. 프로토콜 검증 + 커맨드 빌드
        cmd = self._config.build_set_protocol(mac_address, protocol)
        # 2. hub 식별자(UUID→MAC) 해석 후 MQTT 발행 — UUID 토픽은 허브가 구독 안 함
        hub_mac = resolve_hub_mac(self._hub_service, hub_id)
        await self._command.send_command(hub_mac, [cmd])
        # 3. 추적용 cmd_id 반환 (send_command가 cmd에 채번)
        return {"cmd_id": cmd.cmd_id}
