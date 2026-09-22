"""domain · Service — 설정 변경 요청을 허브가 받아도 되는 명령으로 옮긴다."""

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
