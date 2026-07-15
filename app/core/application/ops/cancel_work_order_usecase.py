from uuid import UUID

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models.work_order import WorkOrderCloseResult
from app.core.ports.work_order_repository import WorkOrderRepository


class CancelWorkOrderUsecase:
    """설치 작업서 취소 — 매장 상태는 건드리지 않는다.

    SCHEDULED가 아닌 작업서는 409, 없는 작업서는 404.
    """

    def __init__(self, work_order_repo: WorkOrderRepository):
        self._work_orders = work_order_repo

    def execute(self, work_order_id: UUID) -> WorkOrderCloseResult:
        result = self._work_orders.cancel_work_order(work_order_id)
        if result.outcome == "NOT_FOUND":
            raise AppException(DashboardErrorCode.WORK_ORDER_NOT_FOUND)
        if result.outcome == "ALREADY_CLOSED":
            raise AppException(DashboardErrorCode.WORK_ORDER_ALREADY_CLOSED)
        return result
