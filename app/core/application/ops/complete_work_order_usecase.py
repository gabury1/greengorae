from uuid import UUID

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models.work_order import WorkOrderCloseResult
from app.core.ports.work_order_repository import WorkOrderRepository


class CompleteWorkOrderUsecase:
    """설치 완료 수동 처리 (설치 SOP 3단계 "완료" 버튼).

    성공 시 매장 ONBOARDING→ACTIVE 승격까지 repo가 단일 트랜잭션으로 수행.
    SCHEDULED가 아닌 작업서는 409, 없는 작업서는 404.
    """

    def __init__(self, work_order_repo: WorkOrderRepository):
        self._work_orders = work_order_repo

    def execute(self, work_order_id: UUID) -> WorkOrderCloseResult:
        result = self._work_orders.complete_work_order(work_order_id)
        if result.outcome == "NOT_FOUND":
            raise AppException(DashboardErrorCode.WORK_ORDER_NOT_FOUND)
        if result.outcome == "ALREADY_CLOSED":
            raise AppException(DashboardErrorCode.WORK_ORDER_ALREADY_CLOSED)
        return result
