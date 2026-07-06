from uuid import UUID

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models.work_order import WorkOrderDetail
from app.core.ports.work_order_repository import WorkOrderRepository


class GetWorkOrderDetailUsecase:
    """설치 작업서 상세 — 장치 목록(배정 스냅샷 + 라이브 상태) 포함."""

    def __init__(self, work_order_repo: WorkOrderRepository):
        self._work_orders = work_order_repo

    def execute(self, work_order_id: UUID) -> WorkOrderDetail:
        detail = self._work_orders.get_work_order_detail(work_order_id)
        if detail is None:
            raise AppException(DashboardErrorCode.WORK_ORDER_NOT_FOUND)
        return detail
