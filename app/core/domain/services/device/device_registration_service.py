"""기기(허브/노드) 등록 서비스.

목적: 디바이스가 최초 접속하거나 재보고할 때 허브와 그 하위 노드를 존재 보장(upsert)한다.
핵심 책임:
  - upsert_hub: MAC만으로 허브 레코드를 멱등 생성/갱신(`Hub.provision` 이 이름·펌웨어 규칙의 정본).
  - upsert_node: 상위 허브 존재를 먼저 검증한 뒤 노드를 upsert(`NodeRepository.announce`).
    고아 노드 생성 방지.
주요 협력자:
  - HubRepository/NodeRepository(포트): 실제 저장/조회는 이 포트 구현(아웃바운드 어댑터)에 위임.
  - Hub/Node(도메인 모델): 반환 타입이자 개념 핵.
  - AppException/DeviceErrorCode(크로스커팅): 허브 부재 등 도메인 오류 신호.
"""

from datetime import datetime

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository


class DeviceRegistrationService:
    def __init__(self, hub_repository: HubRepository, node_repository: NodeRepository):
        self.hub_repository = hub_repository
        self.node_repository = node_repository

    def upsert_hub(self, mac_address: str, *, now: datetime) -> Hub:
        """최초 접속한 허브를 존재 보장한다.

        **이름·펌웨어·상태·id 를 여기서 짓지 않는다** — `Hub.provision` 이 정본이다.
        전에는 이 서비스가 `name=mac_address, firmware_version="unknown",
        status=ONLINE` 을 직접 지어 저장소에 넘겼고, 같은 규칙이 엔티티 docstring 에도
        적혀 있었지만 **그 엔티티는 아무도 안 불렀다**(프로덕션 호출부 0).
        규칙이 두 곳에 있으면 한쪽만 자란다 — 정본을 태운다.
        """
        return self.hub_repository.announce(Hub.provision(mac_address=mac_address, now=now))

    def upsert_node(self, hub_mac: str, node_mac: str, node_type: str, *, now: datetime) -> Node:
        hub = self.hub_repository.find_by(mac_address=hub_mac)
        # WHY: 상위 허브가 없는 노드는 소속이 없는 고아가 되므로 등록 자체를 거부한다.
        if hub is None:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
        # `Node.provision` 이 `NodeType(node_type)` 으로 어휘를 거른다 — 전에는 펌웨어
        # 원시 문자열이 그대로 SQL 까지 가서 CHECK 위반으로 터졌다(포트 Raises 참조).
        return self.node_repository.announce(
            Node.provision(hub_id=hub.id, mac_address=node_mac, node_type=node_type, now=now)
        )
