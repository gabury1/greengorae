"""노드/허브 설정 커맨드 빌더 (순수 도메인 서비스).

목적: 에어컨 IR 노드·허브의 설정 변경 요청을 검증하고, 전송 가능한
      Command 값객체로 조립한다. 실제 발행/전송은 하지 않는다.
핵심 책임:
  - build_set_protocol: 프로토콜 이름을 허브 펌웨어가 소비하는 decode_type 숫자로 변환 (미지원 시 거부)
  - build_set_interval: 센서 보고 주기의 허용 범위 판정
  - build_reset / build_hub_reset: 초기화 커맨드 조립
주요 협력자:
  - app.core.ports.contracts.command.Command (반환 값객체)
  - Aircon / Node (엔티티) — 값 규칙의 정본. 이 서비스는 판정하지 않고 물어본다.
"""

from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.node import Node
from app.core.ports.contracts.command import Command

# 프로토콜 목록·보고 주기 범위의 **정본은 엔티티다**(`Aircon.PROTOCOL_DECODE_TYPES` ·
# `Node.REPORT_INTERVAL_LIMITS`). 전에는 이 파일이 목록을 직접 들고 있어, 같은 규칙이
# DTO 와 두 벌로 갈려 있었다 — 한쪽만 고치면 같은 위반이 422 와 AppException 으로 갈린다.
#
# 여기에 `SUPPORTED_PROTOCOLS = Aircon.PROTOCOL_DECODE_TYPES` 라는 별칭을 잠깐 뒀다가
# 걷었다. 읽는 곳이 하나도 없었고, 같은 dict 객체를 가리켜 누가 손대면 엔티티 정본이
# 오염되는 자리였다.


class NodeConfigService:
    def build_set_protocol(self, mac_address: str, protocol: str) -> Command:
        # 지원 목록 밖이면 커맨드를 만들지 않고 거부 — 허브가 모르는 decode_type을
        # 받아 오작동하는 걸 도메인 경계에서 차단. 판정은 에어컨이 진다.
        decode_type = Aircon.decode_type_for(protocol)
        return Command(
            target=mac_address,
            type="SET_PROTOCOL",
            payload={
                # 이름은 로깅/추적용, decode_type이 허브가 실제 소비하는 값
                "protocol": protocol,
                "decode_type": decode_type,
            },
        )

    def build_set_interval(self, mac_address: str, interval_sec: int) -> Command:
        # 범위 판정은 노드가 진다 — 아래는 노드/네트워크 과부하, 위는 제어에 쓸 만큼
        # 신선하지 않은 선이다.
        Node.ensure_report_interval(interval_sec)
        return Command(
            target=mac_address,
            type="SET_INTERVAL",
            payload={"interval_sec": interval_sec},
        )

    def build_reset(self, mac_address: str) -> Command:
        return Command(target=mac_address, type="RESET")

    def build_hub_reset(self, hub_id: str) -> Command:
        # target이 개별 노드 mac이 아니라 hub_id — 허브 자체 리셋이라 주소 단위가 다름.
        return Command(target=hub_id, type="HUB_RESET")
