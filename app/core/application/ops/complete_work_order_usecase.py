"""application · Usecase — 설치 완료 수동 처리.

설치 SOP 3단계의 "완료" 버튼이다. 작업서를 닫고 딸린 매장을 승격하는 두 쓰기를 한
트랜잭션으로 묶고, 그 안에서 응답 상세까지 읽는다. 판정은 소유하지 않는다 — 닫을 수
있나는 `WorkOrder` 가, 처음 여는 매장인가는 `Store` 가 답한다.

- **잠그는 순서가 계약이다** — work_orders → stores. 반대로 잡는 경로가 생기면 교착이
  열리는데, 그 순서를 강제하는 것은 `execute` 의 문장 순서뿐이라 2·3 단계를 뒤집지 마라.
- **상세를 커밋 전에 읽는다.** 커밋 뒤로 미루면 "상태는 바뀌었는데 응답이 500" 경로가
  열린다. 그 읽기가 안에 있어도 되는 것은 조회 슬롯이 주변 세션에 합류하기 때문이다.
- 전에는 이 셋이 저장소 원자 하나(`WorkOrderRepository.close`) 안에 있었다. 묶인 이유가
  원자성이 아니라 **트랜잭션 경계가 어댑터에만 있어서**였고, 그 결과 저장소가 남의
  애그리거트(`stores`)를 잠그고 리터럴과 비교한 뒤 상태를 직접 썼다 — 엔티티도 어휘도
  안 거쳤다. `UnitOfWork` 가 그 조율을 제자리로 돌렸다.
"""

from datetime import datetime
from typing import Callable, Optional
from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, OpsErrorCode
from app.core.application.ops.result.work_order_close_result import WorkOrderCloseResult
from app.core.domain.models.store.enums.store_status import StoreStatus
from app.core.ports.queries.work_order_queries import WorkOrderQueries
from app.core.ports.repositories.store_repository import StoreRepository
from app.core.ports.repositories.work_order_repository import WorkOrderRepository
from app.core.ports.unit_of_work import UnitOfWork


class CompleteWorkOrderUsecase:
    def __init__(
        self,
        work_order_repository: WorkOrderRepository,
        store_repository: StoreRepository,
        work_order_queries: WorkOrderQueries,
        unit_of_work: UnitOfWork,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.work_order_repository = work_order_repository
        self.store_repository = store_repository
        self.work_order_queries = work_order_queries
        self.unit_of_work = unit_of_work
        # NOTE 이 시각은 **저장되지 않는다.** `WorkOrder.complete` 가 요구하는 `now` 를
        # 채우지만 저장소는 그 값을 `.values()` 에 안 넣고 `func.now()`(DB 시계)를 찍는다
        # (규약 §6 판정 (c)). `Store.activate` 쪽도 같다 — 매장 U 슬롯이
        # `updated_at=func.now()` 다.
        self.clock = clock

    def execute(self, work_order_id: UUID) -> WorkOrderCloseResult:
        """작업서를 완료로 닫고, 딸린 매장 승격까지 한 트랜잭션으로 끝낸다.

        1. `UnitOfWork` 로 트랜잭션을 연다 — 잠그는 순서는 work_orders → stores
        2. `WorkOrderRepository.update` 로 행을 잠그고 `WorkOrder.complete` 전이를
           태운다 — 닫을 수 있나는 그 엔티티가 판정한다
        3. `_promote_store` 로 매장 승격 — 승격 대상인가는 `Store` 가 답하고, 대상이
           아니면 U 슬롯을 아예 안 부른다
        4. 같은 트랜잭션 안에서 상세를 다시 읽는다 — 투영이 비면 404 로 올려 2·3번을
           함께 되돌린다
        5. 경계 밖에서 `WorkOrderCloseResult` 를 세운다

        Args:
            work_order_id: 완료 처리할 작업서. SCHEDULED 여야 한다.
        Returns:
            `outcome="OK"` 인 종료 결과. `store_status` 에는 승격 후(또는 승격 없이
            관측한) 매장 상태가 실리고, 매장을 못 찾으면 None 이다.
        Raises:
            AppException(OpsErrorCode.WORK_ORDER_NOT_FOUND): 그 id 의 작업서가 없을 때(404).
            AppException(OpsErrorCode.WORK_ORDER_ALREADY_CLOSED): 이미 닫힌 작업서일 때(409).
                둘 다 블록을 롤백시킨다 — 전이도 승격도 되돌아간다.
        """
        now = self.clock()

        # 1 트랜잭션을 연다 — 이 안에서 전이·승격·재조회가 한 덩어리로 돈다.
        with self.unit_of_work:
            # 2 작업서를 닫는다 — 닫을 수 있나는 엔티티가 판정한다.
            order = self.work_order_repository.update(work_order_id, lambda o: o.complete(now=now))

            # 3 딸린 매장을 승격한다 — 승격 대상인가는 `Store` 가 답한다.
            store_status = self._promote_store(order.store_id, now=now)

            # 4 상세를 다시 읽는다 — 커밋 전이라 방금 쓴 상태가 보인다(합류하는 슬롯).
            detail = self.work_order_queries.get_work_order_detail(work_order_id)
            if detail is None:
                raise AppException(OpsErrorCode.WORK_ORDER_NOT_FOUND)

        # 5 조립은 경계 밖이다 — 순수 계산이라 트랜잭션을 잡고 있을 이유가 없다.
        return WorkOrderCloseResult.of(detail, store_status=store_status)

    def _promote_store(self, store_id: UUID, *, now: datetime) -> Optional[StoreStatus]:
        """설치 완료에 딸린 매장 승격. 반환은 wire 의 `store_status` 다.

        **여기 사는 이유** — "완료하면 매장이 열린다"는 이 시나리오의 순서지 규칙이 아니다.
        규칙(어느 매장이 대상인가·전이해도 되나)은 `Store` 가 지고, 여기는 그 판정을 묻고
        조건부로 슬롯을 부를 뿐이다. 쓰는 곳이 이 usecase 하나뿐이라 공유 파일에 두지
        않는다 — 두면 공유물처럼 보이고 포트를 인자로 넘기게 된다.

        NOTE **승격 트리거가 둘째로 생기면**(관리자 수동 개통·첫 센서 수신 등) 그때 이 조율을
        도메인 서비스로 올린다. 같은 순서가 두 시나리오에 갈리는 순간이 그 신호다.

        `UnitOfWork` 안에서, **작업서 행을 잠근 뒤에** 불려야 한다 — 잠그는 순서는
        work_orders → stores 다(클래스 docstring).

        승격 대상이 아니면 U 슬롯을 **아예 안 부른다.** 그 슬롯이 통짜 UPDATE 라 부르는
        것만으로 `stores.updated_at` 이 움직이기 때문이다. 전에는 `values(status="ACTIVE")`
        한 컬럼만 써서 **승격이 일어나도 `updated_at` 이 안 움직였다.**

        읽기부터 잠근다(`for_update=True`). 승격을 건너뛰는 갈래도 커밋까지 그 행을 쥐는
        대가를 치르지만, 그래야 이 판정과 U 슬롯의 락 SELECT 가 **같은 값을 본다.**
        전에는 잠그지 않아 두 문장 사이에 매장이 중지될 수 있었고, 그 창을 막는 것은
        `Store.open_first_time` 의 재판정뿐이었다.

        Args:
            store_id: 방금 닫은 작업서가 가리키는 매장.
            now: 전이 시각. 저장되지는 않는다(생성자 주석 참조).
        Returns:
            승격 후(또는 승격 없이 관측한) 매장 상태. 매장이 없으면 `None` — 오늘 FK
            `fk_work_orders_store_id_stores` 가 NO ACTION 이라 도달 불가다. 그 FK 를
            CASCADE 로 바꾸는 마이그레이션이 오면 이 갈래가 살아난다.
        """
        # 고칠 셈으로 읽는다 — 잠그지 않으면 이 줄과 아래 U 슬롯 사이에 매장이
        # 중지될 수 있고, 그러면 판정이 낡은 채로 전이를 태우게 된다.
        store = self.store_repository.find(store_id, for_update=True)
        if store is None:
            return None
        if store.is_awaiting_first_open():
            store = self.store_repository.update(store.id, lambda s: s.open_first_time(now=now))
        return store.status
