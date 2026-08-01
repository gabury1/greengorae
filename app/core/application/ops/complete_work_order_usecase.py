"""설치 완료 수동 처리 유스케이스.

설치 SOP 3단계의 "완료" 버튼을 담당한다. 작업서 전이와 매장 승격을 **한 트랜잭션**
(`UnitOfWork`)으로 묶고, 그 안에서 응답 투영까지 읽는다.

전에는 그 셋이 저장소 원자 하나(`WorkOrderRepository.close`) 안에 있었다. 묶여 있던
이유는 원자성이 아니라 **트랜잭션 경계가 어댑터에만 있어서**였고, 그 결과 저장소가
남의 애그리거트(`stores`)를 잠그고 `"ONBOARDING"` 리터럴과 비교한 뒤 `"ACTIVE"` 를 직접
썼다 — `Store.activate()`/`can_activate()` 도 `StoreStatus` 도 안 거쳤다. 조율이
트랜잭션을 따라 어댑터로 내려온 자리였고, `UnitOfWork` 가 그것을 제자리로 돌린다.

협력자:
- 포트: WorkOrderRepository.update (잠금 → 복원 → 콜백 → 통짜 되쓰기)
- 포트: StoreRepository.find/update (승격 대상 판정과 전이)
- 포트: WorkOrderQueries.get_work_order_detail (같은 트랜잭션 안에서 읽는 응답 투영)
- 포트: UnitOfWork (위 셋을 한 덩어리로)
- 도메인: WorkOrder.complete / Store.activate (전이 실행 정본)
- 크로스커팅: AppException / OpsErrorCode (실패는 예외로 나간다)
"""

from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.core.application.ops.work_order_close import close_result, promote_store
from app.core.ports.contracts.work_order import WorkOrderCloseResultView
from app.core.ports.queries.work_order_queries import WorkOrderQueries
from app.core.ports.repositories.store_repository import StoreRepository
from app.core.ports.repositories.work_order_repository import WorkOrderRepository
from app.core.ports.unit_of_work import UnitOfWork


class CompleteWorkOrderUsecase:
    """설치 완료 수동 처리 (설치 SOP 3단계 "완료" 버튼).

    성공 시 매장 ONBOARDING→ACTIVE 승격까지 한 트랜잭션이다.
    SCHEDULED가 아닌 작업서는 409, 없는 작업서는 404 — 둘 다 도메인 예외로 나간다.
    """

    def __init__(
        self,
        work_order_repository: WorkOrderRepository,
        store_repository: StoreRepository,
        work_order_queries: WorkOrderQueries,
        unit_of_work: UnitOfWork,
        clock: Callable[[], datetime] = utc_now,
    ):
        self._work_orders = work_order_repository
        self._stores = store_repository
        self._work_order_queries = work_order_queries
        self._uow = unit_of_work
        # clock 규약 §2 — usecase 생성자의 키워드 기본값 하나가 앱 시계의 주입점이다.
        # ⚠️ 이 시각은 **저장되지 않는다.** `WorkOrder.complete` 가 요구하는 `now` 를
        # 채우지만 저장소는 그 값을 `.values()` 에 안 넣고 `func.now()`(DB 시계)를 찍는다
        # (규약 §6 판정 (c)). `Store.activate` 쪽도 같다 — 매장 U 슬롯이
        # `updated_at=func.now()` 다.
        self.clock = clock

    def execute(self, work_order_id: UUID) -> WorkOrderCloseResultView:
        now = self.clock()
        # 잠그는 순서: work_orders → stores. 구 `close` 와 같게 유지한다 — 반대로 잡는
        # 경로가 생기면 교착이 열리고, 그 순서를 강제하는 것은 이 문장 순서뿐이다.
        with self._uow:
            # 전이 실행도 판정도 엔티티가 진다. 이미 닫힌 작업서면 여기서
            # WORK_ORDER_ALREADY_CLOSED(409)가, 없으면 저장소가 WORK_ORDER_NOT_FOUND(404)가
            # 올라오고 블록이 롤백된다.
            order = self._work_orders.update(work_order_id, lambda o: o.complete(now=now))
            store_status = promote_store(order.store_id, stores=self._stores, now=now)
            return close_result(
                work_order_id,
                work_order_queries=self._work_order_queries,
                store_status=store_status,
            )
