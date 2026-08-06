"""application · Usecase — 설치 작업서 취소.

예약된 작업서를 취소로 닫는다. 완료와 같은 저장소 슬롯을 부르고 같은 종료 응답을 내지만,
**매장 운영 상태는 손대지 않는다.** 판정은 소유하지 않는다 — 닫을 수 있나는 `WorkOrder` 가
답한다.

- **완료와 갈리는 자리는 매장 승격 유무 하나뿐이고, 없다는 사실이 배선으로 못박혀 있다** —
  이 유즈케이스는 `StoreRepository` 를 안 받는다. 전에는 완료·취소가 같은 저장소 원자
  (`close(id, outcome=…)`)를 불렀고 둘을 가르는 것이 인자 하나였다. 그 인자가 뒤집히면
  취소가 매장을 ACTIVE 로 올렸다.
- **상세를 커밋 전에 읽는다.** 그 읽기가 트랜잭션 안에 있어도 되는 것은 조회 슬롯이 주변
  세션에 합류하기 때문이다. 쓰기가 하나뿐이라 경계가 묶는 것은 "전이와 그 재조회"다.
"""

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
        # clock 규약 §2. 이 시각은 저장되지 않는다 — 완료 쪽과 같은 근거(§6 (c)).
        self.clock = clock

    def execute(self, work_order_id: UUID) -> WorkOrderCloseResult:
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
