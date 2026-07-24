"""설치 작업서 전역 목록 조회 유스케이스.

목적: 상태(status)·매장(store_id) 필터와 limit을 받아 작업서 요약 목록을 돌려준다.
핵심책임: 입력 필터를 포트에 위임하는 얇은 조정자 — 판정/가공 로직 없음.
주요 협력자:
  - WorkOrderRepository (포트): 실제 조회는 이 계약 뒤의 아웃바운드 어댑터가 수행.
  - WorkOrderSummaryView (도메인 모델): 반환 요약 값객체.
"""

from typing import Optional
from uuid import UUID

from app.core.domain.models.ops.enums.work_order_status import WorkOrderStatus
from app.core.ports.read_models.work_order import WorkOrderSummaryView
from app.core.ports.repositories.work_order_repository import WorkOrderRepository


class ListWorkOrdersUsecase:
    """설치 작업서 전역 목록 — 상태/매장 필터 + limit."""

    def __init__(self, work_order_repository: WorkOrderRepository):
        # 구체 구현이 아닌 포트를 주입받아 보관 — 어느 어댑터가 오든 이 유스케이스는 불변.
        self._work_orders = work_order_repository

    def execute(
        self,
        status: Optional[WorkOrderStatus],
        store_id: Optional[UUID],
        limit: int = 50,  # 기본 상한 50 — 무제한 조회로 응답 폭주 방지
    ) -> list[WorkOrderSummaryView]:
        # 필터·상한을 그대로 포트에 전달만 함. 규칙 판정 없이 조회 위임하는 유스케이스 본질.
        return self._work_orders.list_work_orders(
            status=status,
            store_id=store_id,
            limit=limit,
        )
