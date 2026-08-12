"""domain · Service — 스스로 보고해 온 기기의 배치 줄(`hubs`/`nodes`)을 존재 보장한다.

허브·노드가 최초 접속하거나 재보고할 때 그 레코드를 존재 보장(upsert)한다. 이 판정은 기기를
아직 세우기 전이라 붙일 인스턴스가 없고, 노드 쪽은 **상위 허브라는 다른 엔티티**를 봐야
답이 나오므로 어느 한 엔티티에도 담기지 않는다.

⚠️ **`DeviceRegistrationService` 라는 이름은 비워 둔 자리다.** 이 서비스는 기기 대장이
아니라 배치(소속)를 만든다 — `register`(대장 등록) / `assign`(배치·매장 할당) 을 가르면서
전 이름을 내주고 `DeviceAssignmentService` 가 됐다. 앞으로 들어올 **대장 등록 서비스**가
그 이름을 물려받는다. 그때까지 이 자리에 대장 어휘를 다시 들이지 마라.

- upsert_hub: MAC 하나로 멱등 생성/갱신. 이름·펌웨어·상태·id 는 `Hub.provision` 이 정한다.
- upsert_node: 상위 허브가 없으면 HUB_NOT_FOUND 로 거부한다 — 소속 없는 고아 노드를 막는다.
- 부작용: 두 저장소 포트로 행을 만들거나 last_seen 을 밀어 올린다. 되돌리지 않는다.

주요 협력자
- `HubRepository` / `NodeRepository`(포트): 존재 보장 슬롯(`announce`)과 허브 조회.
- `Hub` / `Node`(엔티티): 값 규칙과 초기 상태의 정본(`provision`). 반환 타입이기도 하다.
- `AppException` / `DeviceErrorCode`: 허브 부재를 도메인 에러로 표현.
"""

from datetime import datetime

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository


class DeviceAssignmentService:
    def __init__(self, hub_repository: HubRepository, node_repository: NodeRepository):
        self.hub_repository = hub_repository
        self.node_repository = node_repository

    def upsert_hub(self, mac_address: str, *, now: datetime) -> Hub:
        """최초 접속한 허브를 존재 보장한다.

        **이름·펌웨어·상태·id 를 여기서 짓지 않는다** — `Hub.provision` 이 정본이다.
        같은 규칙을 여기서 한 번 더 지으면 두 벌이 되고, 두 벌이면 한쪽만 자란다.
        """
        return self.hub_repository.announce(Hub.provision(mac_address=mac_address, now=now))

    def upsert_node(self, hub_mac: str, node_mac: str, node_type: str, *, now: datetime) -> Node:
        hub = self.hub_repository.find_by(mac_address=hub_mac)
        # WHY: 상위 허브가 없는 노드는 소속이 없는 고아가 되므로 등록 자체를 거부한다.
        if hub is None:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
        # `Node.provision` 이 `NodeType(node_type)` 으로 어휘를 거른다 — 여기서 안 거르면
        # 펌웨어가 보낸 원시 문자열이 그대로 SQL 까지 가 CHECK 위반으로 터진다
        # (포트 Raises 참조).
        return self.node_repository.announce(
            Node.provision(hub_id=hub.id, mac_address=node_mac, node_type=node_type, now=now)
        )
