"""설치 작업서 취소 유스케이스.

핵심 책임: work_order_id로 SCHEDULED 상태의 작업서를 취소하되, 매장 운영 상태는 손대지 않는다.
완료와 같은 저장소 슬롯(정본 U)을 부르고, 다른 것은 **콜백과 매장 승격 유무** 둘뿐이다.

⚠️ **이 유스케이스는 `StoreRepository` 를 안 받는다.** 취소는 온보딩 승격의 트리거가
아니고, 안 받는 것이 그 계약을 배선으로 못박는 방법이다 — 전에는 완료·취소가 같은
저장소 원자(`close(id, outcome=…)`)를 불렀고 둘을 가르는 것이 인자 하나였다. 그 인자가
뒤집히면 취소가 매장을 ACTIVE 로 올렸다.

주요 협력자:
- WorkOrderRepository.update(포트): 잠금 → 복원 → 콜백 → 통짜 되쓰기.
- WorkOrder.cancel(도메인): 취소 판정과 전이 실행의 정본.
- WorkOrderQueries.get_work_order_detail(조회 포트): 같은 트랜잭션 안에서 읽는 응답 투영.
- UnitOfWork(포트): 전이와 그 투영 읽기를 한 덩어리로.
- AppException / OpsErrorCode(common): 실패를 프레젠테이션 계층으로 올리는 통로.
"""

from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.core.application.ops.work_order_close import close_result
from app.core.ports.contracts.work_order import WorkOrderCloseResultView
from app.core.ports.queries.work_order_queries import WorkOrderQueries
from app.core.ports.repositories.work_order_repository import WorkOrderRepository
from app.core.ports.unit_of_work import UnitOfWork


class CancelWorkOrderUsecase:
    """설치 작업서 취소 — 매장 상태는 건드리지 않는다.

    SCHEDULED가 아닌 작업서는 409, 없는 작업서는 404 — 둘 다 도메인 예외로 나간다.
    """

    def __init__(
        self,
        work_order_repository: WorkOrderRepository,
        work_order_queries: WorkOrderQueries,
        unit_of_work: UnitOfWork,
        clock: Callable[[], datetime] = utc_now,
    ):
        self._work_orders = work_order_repository
        self._work_order_queries = work_order_queries
        self._uow = unit_of_work
        # clock 규약 §2. 이 시각은 저장되지 않는다 — 완료 쪽과 같은 근거(§6 (c)).
        self.clock = clock

    def execute(self, work_order_id: UUID) -> WorkOrderCloseResultView:
        now = self.clock()
        with self._uow:
            # 판정도 전이도 `WorkOrder.cancel` 이 진다. 이미 닫혔으면 여기서
            # WORK_ORDER_ALREADY_CLOSED(409)가 올라오고 블록이 롤백된다.
            self._work_orders.update(work_order_id, lambda o: o.cancel(now=now))
            # `store_status=None` 이 취소의 wire 계약이다(`dashboard_cancel_work_order.json`).
            return close_result(
                work_order_id,
                work_order_queries=self._work_order_queries,
                store_status=None,
            )
