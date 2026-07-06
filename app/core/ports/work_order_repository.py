from datetime import date
from typing import Optional, Protocol
from uuid import UUID

from app.core.domain.models.work_order import (
    WorkOrderCloseResult,
    WorkOrderDetail,
    WorkOrderSummary,
)


class WorkOrderRepository(Protocol):
    def create_work_order(
        self,
        store_id: UUID,
        installer_name: str,
        installer_phone: Optional[str],
        scheduled_date: date,
        note: Optional[str],
        hub_ids: list[UUID],
        node_ids: list[UUID],
    ) -> WorkOrderDetail:
        """작업서 + 장치 조인(스냅샷 포함)을 단일 트랜잭션으로 INSERT."""
        ...

    def list_work_orders(
        self,
        status: Optional[str] = None,
        store_id: Optional[UUID] = None,
        limit: int = 50,
    ) -> list[WorkOrderSummary]: ...

    def get_work_order_detail(self, work_order_id: UUID) -> Optional[WorkOrderDetail]: ...

    def complete_work_order(self, work_order_id: UUID) -> WorkOrderCloseResult:
        """단일 트랜잭션: SCHEDULED → COMPLETED + completed_at 기록,
        매장이 ONBOARDING이면 ACTIVE로 전환(그 외 상태는 그대로 두는 멱등 승격)."""
        ...

    def cancel_work_order(self, work_order_id: UUID) -> WorkOrderCloseResult:
        """단일 트랜잭션: SCHEDULED → CANCELED + canceled_at 기록. 매장 상태 불변."""
        ...
