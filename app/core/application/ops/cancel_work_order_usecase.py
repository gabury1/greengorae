"""application · Usecase — 설치 작업서 취소.

예약된 작업서를 취소로 닫는다. 완료와 같은 저장소 슬롯을 부르고 같은 종료 응답을 내지만,
**매장 운영 상태는 손대지 않는다.** 판정은 소유하지 않는다 — 닫을 수 있나는 `WorkOrder` 가
답한다.

- **완료와 갈리는 자리는 매장 승격 유무 하나뿐이고, 없다는 사실이 배선으로 못박혀 있다** —
  이 유즈케이스는 `StoreRepository` 를 안 받는다.
- **이 시각(`clock`)은 저장되지 않는다** — 완료 쪽과 같은 근거다(규약 §6 판정 (c)).
- **상세를 커밋 전에 읽는다.** 그 읽기가 트랜잭션 안에 있어도 되는 것은 조회 슬롯이 주변
  세션에 합류하기 때문이다.
- **쓰기가 하나뿐인데 경계를 여는 이유.** UoW 의 판별식은 *"이 둘이 갈리면 데이터가
  깨지나"* 이고, 그 기준으로만 보면 여기는 밖이다 — 묶을 두 번째 쓰기가 없고 `update`
  슬롯 자체가 이미 원자다. 그래도 남기는 것은 **걷어서 얻는 것이 없기 때문**이다:
  트랜잭션이 짧아지는 것뿐인데 그 안에 도는 것은 슬롯 하나와 읽기 하나다. 반대로 잃는
  것은 둘이다 — 읽기가 커밋 뒤로 가면 "취소는 됐는데 응답이 500" 이 열리고(재시도하면
  409 ALREADY_CLOSED 를 받는다), 완료 쪽과 모양이 갈려 다음 사람이 "왜 여기만 없지"를
  되묻는다.
  NOTE 그 500 갈래는 오늘 도달 불가다(FK `fk_work_orders_store_id_stores` 가 NO ACTION
  이고 상세 투영이 inner join 이다). 즉 **이 경계가 막고 있는 것은 지금 일어나지 않는
  일**이라, 언젠가 걷어도 데이터는 안 깨진다 — 걷을 때 함께 볼 것은 완료 쪽 대칭이다.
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
