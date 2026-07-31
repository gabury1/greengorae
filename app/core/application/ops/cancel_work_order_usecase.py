"""설치 작업서 취소 유스케이스.

핵심 책임: work_order_id로 SCHEDULED 상태의 작업서를 취소하되, 매장 운영 상태는 손대지 않는다.
포트가 반환한 outcome(NOT_FOUND / ALREADY_CLOSED / 성공)을 대시보드 에러코드로 매핑한다.
주요 협력자:
- WorkOrderRepository(포트): 실제 취소 수행 및 outcome 산출을 위임받는 driven 계약.
- WorkOrderStatus(도메인): 어디로 닫는지 = 원자 close 의 outcome 인자.
- WorkOrderCloseResultView(도메인): 취소 결과를 담아 호출자에게 돌려주는 값.
- AppException / OpsErrorCode(common): 실패를 프레젠테이션 계층으로 올리는 크로스커팅 에러 통로.
"""

from uuid import UUID

from app.common.error import AppException, OpsErrorCode
from app.core.domain.models.ops.enums.work_order_status import WorkOrderStatus
from app.core.ports.contracts.work_order import WorkOrderCloseResultView
from app.core.ports.repositories.work_order_repository import WorkOrderRepository


class CancelWorkOrderUsecase:
    """설치 작업서 취소 — 매장 상태는 건드리지 않는다.

    SCHEDULED가 아닌 작업서는 409, 없는 작업서는 404.
    """

    def __init__(self, work_order_repository: WorkOrderRepository):
        self._work_orders = work_order_repository

    def execute(self, work_order_id: UUID) -> WorkOrderCloseResultView:
        # 취소 판정·수행은 포트 뒤로 위임. 유스케이스는 결과 outcome을 에러코드로 번역만 한다.
        # 완료와 같은 원자(`close`)를 부르되 outcome 만 다르다 — 매장 승격은 그 인자로 갈린다.
        result = self._work_orders.close(work_order_id, outcome=WorkOrderStatus.CANCELED)
        # NOT_FOUND → 404: 없는 작업서.
        if result.outcome == "NOT_FOUND":
            raise AppException(OpsErrorCode.WORK_ORDER_NOT_FOUND)
        # ALREADY_CLOSED → 409: SCHEDULED가 아니라 이미 종료/취소된 상태라 취소 불가.
        if result.outcome == "ALREADY_CLOSED":
            raise AppException(OpsErrorCode.WORK_ORDER_ALREADY_CLOSED)
        return result
