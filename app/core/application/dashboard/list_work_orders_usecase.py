from typing import Optional
from uuid import UUID

from app.core.domain.models.work_order import WorkOrderSummary
from app.core.ports.work_order_repository import WorkOrderRepository


class ListWorkOrdersUsecase:
    """설치 작업서 전역 목록 — 상태/매장 필터 + limit."""

    def __init__(self, work_order_repo: WorkOrderRepository):
        self._work_orders = work_order_repo

    def execute(
        self,
        status: Optional[str],
        store_id: Optional[UUID],
        limit: int = 50,
    ) -> list[WorkOrderSummary]:
        return self._work_orders.list_work_orders(status=status, store_id=store_id, limit=limit)
