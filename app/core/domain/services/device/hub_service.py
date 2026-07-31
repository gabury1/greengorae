"""허브(Hub) 등록·해제·조회 서비스.

핵심 책임:
  - register/unregister: 허브를 매장에 귀속/해제하고, 그 사실을 audit 로그로 남긴다.
  - get_detail/list_by_store/get_by_id/list_unregistered: 조회 위임(read-through).
주요 협력자:
  - HubRepository(포트): 허브 영속성 I/O의 유일한 출구.
  - NodeRepository(포트): unregister 가 하위 노드↔에어컨 매핑을 끊을 때만 쓴다 —
    목적은 허브 해제지만 실제로 쓰는 테이블이 nodes 라 Node 포트를 경유한다.
  - StoreRepository(포트): 등록 대상 매장의 존재 확인.
  - Hub / HubWithNodesView(도메인 모델): 반환 타입.
  - AppException/DeviceErrorCode/StoreErrorCode(크로스커팅): 동작 실패를 표준 에러로 표현.
"""

import logging
from uuid import UUID

from app.common.error import AppException, DeviceErrorCode, StoreErrorCode
from app.core.domain.models.device.hub import Hub
from app.core.ports.contracts.composite import HubWithNodesView
from app.core.ports.queries.device_queries import DeviceQueries
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository
from app.core.ports.repositories.store_repository import StoreRepository


logger = logging.getLogger(__name__)


class HubService:
    def __init__(
        self,
        hub_repository: HubRepository,
        node_repository: NodeRepository,
        device_queries: DeviceQueries,
        store_repository: StoreRepository,
    ):
        self.hub_repository = hub_repository
        self.node_repository = node_repository
        self.device_queries = device_queries
        self.store_repository = store_repository

    def register(self, mac_address: str, store_id: UUID, name: str) -> Hub:
        hub = self.hub_repository.find_hub_by_mac(mac_address)
        # MAC로 못 찾음 = 애초에 공장/부트스트랩 등록 자체가 안 된 허브.
        # (이미 등록됨이 아니라 '미등록 허브가 없다'는 의미의 에러코드)
        if hub is None:
            raise AppException(DeviceErrorCode.HUB_NOT_UNREGISTERED)
        # store_id가 이미 박혀 있으면 다른 매장이 선점한 상태 → 중복 등록 차단.
        if hub.store_id is not None:
            raise AppException(DeviceErrorCode.HUB_ALREADY_REGISTERED)
        # 무결성은 DB FK(fk_hubs_store_id_stores)가 지킨다 — 여기서 선검증하는 건
        # IntegrityError(500) 대신 STORE_NOT_FOUND(404)를 주기 위해서다(aircon_service.create와 동일).
        if not self.store_repository.store_exists(store_id):
            raise AppException(StoreErrorCode.STORE_NOT_FOUND)
        self.hub_repository.update_hub_store(hub.id, store_id)
        self.hub_repository.update_hub_name(hub.id, name)
        logger.info(
            "허브 등록",
            extra={
                "_obs": {
                    "event": "hub_registered",
                    "log_group": "audit",
                    "payload": {
                        "store_id": str(store_id),
                        "hub_id": str(hub.id),
                        "hub_mac": hub.mac_address,
                    },
                }
            },
        )
        # DB를 다시 읽지 않고, 방금 적용한 값으로 in-memory 사본을 만들어 반환(왕복 절약).
        return hub.model_copy(update={"store_id": store_id, "name": name})

    def unregister(self, hub_id: UUID, store_id: UUID) -> int:
        # store_id까지 매칭해 조회 = 남의 매장 허브를 해제하지 못하게 하는 소유권 가드.
        hub = self.hub_repository.find_hub(store_id, hub_id)
        if hub is None:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
        # store 분리 전에 하위 노드↔에어컨 매핑을 먼저 끊어 고아 매핑을 방지.
        count = self.node_repository.clear_nodes_aircon_by_hub(hub_id)
        self.hub_repository.update_hub_store(hub_id, None)
        logger.info(
            "허브 해제",
            extra={
                "_obs": {
                    "event": "hub_unregistered",
                    "log_group": "audit",
                    "payload": {
                        "store_id": str(store_id),
                        "hub_id": str(hub_id),
                        "hub_mac": hub.mac_address,
                    },
                }
            },
        )
        return count  # 정리된 노드-에어컨 매핑 수

    def get_detail(self, store_id: UUID, hub_id: UUID) -> HubWithNodesView | None:
        return self.device_queries.find_hub_with_nodes(store_id, hub_id)

    def list_by_store(self, store_id: UUID) -> list[Hub]:
        return self.hub_repository.find_hubs_by_store(store_id)

    def get_by_id(self, hub_id: UUID) -> Hub | None:
        return self.hub_repository.find_hub_by_id(hub_id)

    def resolve_mac(self, hub_id: str) -> str:
        """허브 식별자를 MAC으로 해석한다 — UUID면 매핑을 조회하고, 아니면 이미 MAC으로 본다.

        허브 신원 해석 규칙: 외부에서 들어오는 허브 식별자는 UUID(내부 id)와
        MAC(허브가 스스로 쓰는 주소) 두 형식을 모두 허용한다. UUID면 매핑을 조회해
        MAC으로 바꾸고, 매핑이 없으면 HUB_NOT_FOUND로 승격한다.
        발행 토픽이 MAC 기준이므로 이 해석을 건너뛰면 명령이 유실된다.
        """
        # UUID 파싱 성공/실패를 형식 판별기로 사용 — 실패(ValueError)면 MAC 형식 문자열로 취급해
        # DB 조회 없이 그대로 통과시킨다(허브가 이미 MAC을 보낸 경로 지원).
        try:
            hub_uuid = UUID(hub_id)
        except ValueError:
            return hub_id  # 이미 MAC 형식
        hub = self.get_by_id(hub_uuid)
        if hub is None:
            # 유효한 UUID지만 매핑 없음 = 도메인 에러로 승격(호출측 유스케이스가 일관된 에러 처리).
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
        return hub.mac_address

    def list_unregistered(self) -> list[Hub]:
        return self.hub_repository.find_unregistered_hubs()
