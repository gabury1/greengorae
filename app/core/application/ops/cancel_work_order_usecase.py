"""application · Usecase — 설치 작업서 취소."""

from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, OpsErrorCode
from app.core.application.ops.result.work_order_close_result import WorkOrderCloseResult
from app.core.ports.queries.work_order_queries import WorkOrderQueries
from app.core.ports.repositories.work_order_repository import WorkOrderRepository
from app.core.ports.unit_of_work import UnitOfWork


class CancelWorkOrderUsecase:
    def __init__(
        self,
        work_order_repository: WorkOrderRepository,
        work_order_queries: WorkOrderQueries,
        unit_of_work: UnitOfWork,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.work_order_repository = work_order_repository
        self.work_order_queries = work_order_queries
        self.unit_of_work = unit_of_work
        self.clock = clock

    def execute(self, *, work_order_id: UUID) -> WorkOrderCloseResult:
        """작업서를 취소로 닫는다 — 매장 상태는 손대지 않는다.

        1. `UnitOfWork` 로 트랜잭션을 연다
        2. `WorkOrderRepository.update` 로 행을 잠그고 `WorkOrder.cancel` 전이를
           태운다 — 닫을 수 있나는 그 엔티티가 판정한다
        3. 같은 트랜잭션 안에서 상세를 다시 읽는다 — 투영이 비면 404 로 올려 2번 전이까지
           되돌린다
        4. 경계 밖에서 `WorkOrderCloseResult` 를 세운다

        Args:
            work_order_id: 취소할 작업서. SCHEDULED 여야 한다.
        Returns:
            `outcome="OK"` 인 종료 결과. `store_status` 는 **항상 None** 이다.
        Raises:
            AppException(OpsErrorCode.WORK_ORDER_NOT_FOUND): 그 id 의 작업서가 없을 때(404).
            AppException(OpsErrorCode.WORK_ORDER_ALREADY_CLOSED): 이미 닫힌 작업서일 때(409).
                둘 다 블록을 롤백시킨다.
        """

        now = self.clock()

        # 1 트랜잭션을 연다 — 전이와 재조회가 한 덩어리로 돈다.
        with self.unit_of_work:
            # 2 작업서를 닫는다 — 닫을 수 있나는 엔티티가 판정한다.
            self.work_order_repository.update(work_order_id, lambda o: o.cancel(now=now))

            # 3 상세를 다시 읽는다 — 커밋 전이라 방금 쓴 상태가 보인다(합류하는 슬롯).
            detail = self.work_order_queries.get_work_order_detail(work_order_id)
            if detail is None:
                raise AppException(OpsErrorCode.WORK_ORDER_NOT_FOUND)

        # 4 조립은 경계 밖이다. `store_status=None` 이 취소의 wire 계약이다.
        return WorkOrderCloseResult.of(detail, store_status=None)
