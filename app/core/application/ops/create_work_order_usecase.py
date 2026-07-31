"""설치 작업서(work order) 생성 유스케이스.

목적: 설치 SOP 2단계 말미에 매장/허브/노드 매핑 스냅샷을 담은 작업서를 만든다.
핵심 책임: 매장 존재 → 장치 dedup → 허브·노드가 해당 매장 소속인지 검증 →
  작업서+장치 조인 INSERT까지의 순서를 조율(검증 실패 시 도메인 에러코드로 중단).
주요 협력자:
  - HubRepository/NodeRepository (포트): 허브·노드 조회로 유효성 검증
  - StoreRepository (포트): 매장 존재 확인
  - WorkOrderRepository (포트): 작업서+장치 스냅샷을 단일 트랜잭션으로 생성
  - WorkOrderDetailView (도메인 모델): 생성 결과 반환 타입
  - AppException/OpsErrorCode/DeviceErrorCode/StoreErrorCode (공통): 검증 실패를 계약된 에러로 표현
"""

from datetime import date
from typing import Optional
from uuid import UUID

from app.common.error import AppException, DeviceErrorCode, OpsErrorCode, StoreErrorCode
from app.core.ports.contracts.work_order import WorkOrderDetailView
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository
from app.core.ports.repositories.store_repository import StoreRepository
from app.core.ports.repositories.work_order_repository import WorkOrderRepository


class CreateWorkOrderUsecase:
    """설치 작업서 생성 (설치 SOP 2단계 말미 — 장치 매핑 직후).

    실행 흐름:
        1. 매장 존재 확인 — 없으면 STORE_NOT_FOUND
        2. 장치 id dedup — 둘 다 비면 WORK_ORDER_EMPTY_DEVICES
        3. 허브: 존재(HUB_NOT_FOUND) + 해당 매장 소속(WORK_ORDER_DEVICE_NOT_IN_STORE)
           노드: 존재(NODE_NOT_FOUND) + 소속 허브가 해당 매장 소속.
           에어컨 페어링 여부는 묻지 않는다 — 페어링 전 노드도 설치 대상.
        4. 작업서 + 장치 조인(스냅샷) INSERT — repo가 단일 트랜잭션 보장
    """

    def __init__(
        self,
        work_order_repository: WorkOrderRepository,
        hub_repository: HubRepository,
        node_repository: NodeRepository,
        store_repository: StoreRepository,
    ):
        self._work_orders = work_order_repository
        self._hubs = hub_repository
        self._nodes = node_repository
        self._stores = store_repository

    def execute(
        self,
        store_id: UUID,
        installer_name: str,
        installer_phone: Optional[str],
        scheduled_date: date,
        note: Optional[str],
        hub_ids: list[UUID],
        node_ids: list[UUID],
    ) -> WorkOrderDetailView:
        # 매장 먼저 확인 — 뒤 장치 검증이 '해당 매장 소속' 기준이므로 매장이 선결 조건.
        if not self._stores.store_exists(store_id):
            raise AppException(StoreErrorCode.STORE_NOT_FOUND)

        # dict.fromkeys: 입력 순서를 보존하면서 중복 id 제거(같은 장치 두 번 매핑 방지).
        hub_ids = list(dict.fromkeys(hub_ids))
        node_ids = list(dict.fromkeys(node_ids))
        # 허브·노드 둘 다 비면 매핑할 장치가 없는 빈 작업서 — 무의미하므로 거부.
        if not hub_ids and not node_ids:
            raise AppException(OpsErrorCode.WORK_ORDER_EMPTY_DEVICES)

        for hub_id in hub_ids:
            hub = self._hubs.find_hub_by_id(hub_id)
            if hub is None:
                raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
            # 타 매장 허브를 이 매장 작업서에 끌어오는 것 차단(소속 경계 강제).
            if hub.store_id != store_id:
                raise AppException(OpsErrorCode.WORK_ORDER_DEVICE_NOT_IN_STORE)

        for node_id in node_ids:
            node = self._nodes.find_node(node_id)
            if node is None:
                raise AppException(DeviceErrorCode.NODE_NOT_FOUND)
            # 노드는 자체 store_id가 없어 소속 허브를 통해 매장 소속을 역추적한다.
            hub = self._hubs.find_hub_by_id(node.hub_id)
            if hub is None or hub.store_id != store_id:
                raise AppException(OpsErrorCode.WORK_ORDER_DEVICE_NOT_IN_STORE)

        # 검증 통과분만 넘겨 repo가 작업서+장치 조인을 단일 트랜잭션으로 커밋.
        return self._work_orders.create_work_order(
            store_id=store_id,
            installer_name=installer_name,
            installer_phone=installer_phone,
            scheduled_date=scheduled_date,
            note=note,
            hub_ids=hub_ids,
            node_ids=node_ids,
        )
