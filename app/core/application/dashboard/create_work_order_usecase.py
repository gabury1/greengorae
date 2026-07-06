from datetime import date
from typing import Optional
from uuid import UUID

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models.work_order import WorkOrderDetail
from app.core.ports.device_repository import DeviceRepository
from app.core.ports.work_order_repository import WorkOrderRepository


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

    def __init__(self, work_order_repo: WorkOrderRepository, device_repo: DeviceRepository):
        self._work_orders = work_order_repo
        self._devices = device_repo

    def execute(
        self,
        store_id: UUID,
        installer_name: str,
        installer_phone: Optional[str],
        scheduled_date: date,
        note: Optional[str],
        hub_ids: list[UUID],
        node_ids: list[UUID],
    ) -> WorkOrderDetail:
        if not self._devices.store_exists(store_id):
            raise AppException(DashboardErrorCode.STORE_NOT_FOUND)

        hub_ids = list(dict.fromkeys(hub_ids))
        node_ids = list(dict.fromkeys(node_ids))
        if not hub_ids and not node_ids:
            raise AppException(DashboardErrorCode.WORK_ORDER_EMPTY_DEVICES)

        for hub_id in hub_ids:
            hub = self._devices.find_hub_by_id(hub_id)
            if hub is None:
                raise AppException(DashboardErrorCode.HUB_NOT_FOUND)
            if hub.store_id != store_id:
                raise AppException(DashboardErrorCode.WORK_ORDER_DEVICE_NOT_IN_STORE)

        for node_id in node_ids:
            node = self._devices.find_node(node_id)
            if node is None:
                raise AppException(DashboardErrorCode.NODE_NOT_FOUND)
            hub = self._devices.find_hub_by_id(node.hub_id)
            if hub is None or hub.store_id != store_id:
                raise AppException(DashboardErrorCode.WORK_ORDER_DEVICE_NOT_IN_STORE)

        return self._work_orders.create_work_order(
            store_id=store_id,
            installer_name=installer_name,
            installer_phone=installer_phone,
            scheduled_date=scheduled_date,
            note=note,
            hub_ids=hub_ids,
            node_ids=node_ids,
        )
