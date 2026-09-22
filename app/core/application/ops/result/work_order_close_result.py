"""application · Result — 설치 작업서 종료(완료·취소) 응답 본문."""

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
