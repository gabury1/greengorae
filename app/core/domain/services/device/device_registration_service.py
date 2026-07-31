"""기기(허브/노드) 등록 서비스.

목적: 디바이스가 최초 접속하거나 재보고할 때 허브와 그 하위 노드를 존재 보장(upsert)한다.
핵심 책임:
  - upsert_hub: MAC만으로 허브 레코드를 멱등 생성/갱신(펌웨어 미상은 "unknown" 기본값).
  - upsert_node: 상위 허브 존재를 먼저 검증한 뒤 노드를 upsert(`NodeRepository.announce`).
    고아 노드 생성 방지.
주요 협력자:
  - HubRepository/NodeRepository(포트): 실제 저장/조회는 이 포트 구현(아웃바운드 어댑터)에 위임.
  - Hub/Node(도메인 모델): 반환 타입이자 개념 핵.
  - AppException/DeviceErrorCode(크로스커팅): 허브 부재 등 도메인 오류 신호.
"""

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository


class DeviceRegistrationService:
    def __init__(self, hub_repository: HubRepository, node_repository: NodeRepository):
        self.hub_repository = hub_repository
        self.node_repository = node_repository

    def upsert_hub(self, mac_address: str) -> Hub:
        # 최초 접속 시 이름/펌웨어를 알 수 없으므로 MAC을 이름 자리표시자로, 펌웨어는 "unknown"으로.
        # 이후 실제 보고가 오면 갱신되는 것을 전제로 한 멱등 upsert.
        # 상태 전이 결정은 도메인 몫: heartbeat 수신 = ONLINE 복귀(저장소는 이 값을 반영만).
        return self.hub_repository.announce(
            mac_address=mac_address,
            name=mac_address,
            firmware_version="unknown",
            status=DeviceStatus.ONLINE,
        )

    def upsert_node(self, hub_mac: str, node_mac: str, node_type: str) -> Node:
        hub = self.hub_repository.find_by(mac_address=hub_mac)
        # WHY: 상위 허브가 없는 노드는 소속이 없는 고아가 되므로 등록 자체를 거부한다.
        if hub is None:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
        # 센서 리포트 수신 = ONLINE 전이(도메인 결정, 저장소 반영만).
        return self.node_repository.announce(
            hub_id=hub.id,
            mac_address=node_mac,
            node_type=node_type,
            firmware_version="unknown",
            status=DeviceStatus.ONLINE,
        )
