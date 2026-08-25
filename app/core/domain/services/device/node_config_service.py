"""domain · Service — 설정 변경 요청을 허브가 받아도 되는 명령으로 옮긴다.

에어컨 IR 노드·허브의 설정 변경 요청을 펌웨어 어휘(`Command`)로 조립한다. 값이 유효한지는
판정하지 않고 **엔티티에 물어본다** — 요청 자체는 아직 어느 노드 인스턴스에도 붙어 있지
않고(주소만 문자열로 온다), 프로토콜 어휘는 에어컨이·보고 주기 범위는 노드가 소유한다.
실제 발행·전송은 하지 않는다. I/O 도 상태도 없다.

- build_set_protocol: 지원 목록 밖 프로토콜이면 커맨드를 만들지 않고 거부한다 —
  허브가 모르는 decode_type 을 받아 오작동하는 것을 도메인 경계에서 막는다.
- build_set_interval: 보고 주기 범위 판정. 아래는 노드/네트워크 과부하, 위는 제어에 쓸 만큼
  신선하지 않은 선이다.
- build_reset / build_hub_reset: 초기화 커맨드 조립. 주소 단위가 서로 다르다.

주요 협력자
- `Command`(포트 계약): 반환 값객체.
- `Aircon` / `Node`(엔티티): 값 규칙의 정본. 프로토콜 어휘는 `AirconProtocol` 이 이름과
  decode_type 을 함께 들고, 보고 주기 범위는 `Node.REPORT_INTERVAL_LIMITS` 가 든다.
  같은 규칙을 이 파일이 다시 들면 DTO 와 두 벌이 되고, 그러면 같은 위반이 한쪽에서는
  422 로 다른 쪽에서는 AppException 으로 갈린다.
"""

from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.node import Node
from app.core.ports.contracts.command import Command


class NodeConfigService:
    """설정 변경 요청을 허브가 받아도 되는 명령으로 옮기는 조립을 진다."""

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
