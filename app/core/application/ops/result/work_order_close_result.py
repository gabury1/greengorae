"""application · Result — 설치 작업서 종료(완료·취소) 응답 본문.

돌려주는 usecase 둘: `CompleteWorkOrderUsecase` · `CancelWorkOrderUsecase`. 어느 한쪽
파일에 두면 다른 쪽이 타입 하나 때문에 형제를 import 하게 된다 — 그래서 이 폴더가 자리다.
조립도 아래 `of` 가 진다. 전에는 응용층 조각(`work_order_close.close_result`)이 옮겨
담았는데, 그러자 **하나만 쓰는 승격 조율까지 그 파일에 얹혀 공유물처럼 읽혔다.**

담는 것은 셋이다: 판정 표시(`outcome`), 종료 직후의 작업서 상세, 그리고 완료에 딸린
매장 승격 결과. 상세는 `WorkOrderDetailResult` 를 그대로 품는다 — 같은 것을 답하는
자리라 모양을 두 벌로 가르지 않는다.

- NOTE `outcome` 의 Literal 은 **좁히지 않는다.** 오늘 나가는 값은 `"OK"` 뿐이고 실패 두
  갈래는 예외로 올라가지만, 이 세 값이 wire 스냅샷(`dashboard_complete_work_order` ·
  `dashboard_cancel_work_order`)에 얼어 있어 좁히면 계약을 바꾸는 셈이 된다.
- NOTE 선언 순서가 계약이다 — 라우터가 `success()` 로 통과시키고 위 두 스냅샷이 응답
  바이트를 그대로 박제한다.
"""

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict

from app.core.application.ops.result.work_order_detail_result import WorkOrderDetailResult
from app.core.domain.models.store.enums.store_status import StoreStatus
from app.core.ports.contracts.work_order import WorkOrderDetailView


class WorkOrderCloseResult(BaseModel):
    """완료·취소가 공유하는 종료 응답 — 무엇이 닫혔고 매장이 어디로 갔는가."""

    # 응답 본문 그 자체다 — 라우터가 이 타입을 그대로 통과시킨다.
    model_config = ConfigDict(frozen=True)

    # 오늘 나가는 값은 "OK" 하나다. 못 찾음·이미 닫힘은 응답이 아니라 예외로 나가
    # 404/409 가 된다(`WORK_ORDER_NOT_FOUND` · `WORK_ORDER_ALREADY_CLOSED`).
    outcome: Literal["OK", "NOT_FOUND", "ALREADY_CLOSED"]
    # 종료 직후 다시 읽은 상세. `outcome` 이 "OK" 인 한 항상 채워진다.
    work_order: Optional[WorkOrderDetailResult]
    # ONBOARDING | ACTIVE | INACTIVE | ARCHIVED. 취소는 항상 None, 완료도 매장을 못 찾으면 None.
    store_status: Optional[StoreStatus]

    @classmethod
    def of(
        cls, detail: WorkOrderDetailView, *, store_status: Optional[StoreStatus]
    ) -> "WorkOrderCloseResult":
        """종료 직후 다시 읽은 상세로 결과를 세운다.

        `outcome` 은 여기서 항상 `"OK"` 다 — 실패 두 갈래는 응답이 아니라 예외로 나간다
        (`WORK_ORDER_NOT_FOUND` · `WORK_ORDER_ALREADY_CLOSED`). 구 계약도 실질은 같았다:
        저장소가 그 두 문자열을 돌려주면 유스케이스가 그 자리에서 같은 코드의 예외로
        바꿨고, 두 문자열이 응답에 실린 적은 없다.

        Args:
            detail: 종료 직후 **같은 트랜잭션 안에서** 읽은 상세 투영. 부르는 쪽이
                `None` 을 걸러 404 로 올린다 — 여기는 있는 것만 받는다.
            store_status: 완료가 관측·갱신한 매장 상태. 취소는 항상 None 을 넘긴다.
        """
        return cls(
            outcome="OK",
            work_order=WorkOrderDetailResult.of(detail),
            store_status=store_status,
        )
