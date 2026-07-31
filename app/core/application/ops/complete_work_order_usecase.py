"""설치 완료 수동 처리 유스케이스.

설치 SOP 3단계의 "완료" 버튼을 담당한다. WorkOrderRepository 포트를 통해
작업서 완료(+ 성공 시 매장 ONBOARDING→ACTIVE 승격)를 단일 트랜잭션으로 위임하고,
repo가 돌려준 outcome을 대시보드용 AppException으로 번역한다.

협력자:
- 포트: WorkOrderRepository.close (실제 트랜잭션·상태 전이 수행)
- 도메인: WorkOrderStatus (어디로 닫는지 = 원자 close 의 outcome 인자)
- 도메인: WorkOrderCloseResultView (완료 결과 값객체, outcome 필드 판독)
- 크로스커팅: AppException / OpsErrorCode (실패 outcome → HTTP 계층 에러 매핑)
"""

from uuid import UUID

from app.common.error import AppException, OpsErrorCode
from app.core.domain.models.ops.enums.work_order_status import WorkOrderStatus
from app.core.ports.contracts.work_order import WorkOrderCloseResultView
from app.core.ports.repositories.work_order_repository import WorkOrderRepository


class CompleteWorkOrderUsecase:
    """설치 완료 수동 처리 (설치 SOP 3단계 "완료" 버튼).

    성공 시 매장 ONBOARDING→ACTIVE 승격까지 repo가 단일 트랜잭션으로 수행.
    SCHEDULED가 아닌 작업서는 409, 없는 작업서는 404.
    """

    def __init__(self, work_order_repository: WorkOrderRepository):
        self._work_orders = work_order_repository

    def execute(self, work_order_id: UUID) -> WorkOrderCloseResultView:
        # 완료·취소는 한 원자(`close`)의 두 outcome 이다 — 이 유스케이스가 고르는 것은
        # "어디로 닫나" 하나뿐이고, 잠금·판정·매장 승격·재조회는 포트 뒤 한 트랜잭션이다.
        result = self._work_orders.close(work_order_id, outcome=WorkOrderStatus.COMPLETED)
        # repo는 예외 대신 outcome 문자열로 실패를 알린다(판정은 repo/도메인이 소유).
        # 유스케이스는 그 결과를 웹 계층이 이해하는 도메인 에러코드로만 번역한다.
        if result.outcome == "NOT_FOUND":
            raise AppException(OpsErrorCode.WORK_ORDER_NOT_FOUND)
        if result.outcome == "ALREADY_CLOSED":
            # SCHEDULED가 아닌(이미 닫힌/진행 불가) 작업서 → 409 계열로 매핑.
            raise AppException(OpsErrorCode.WORK_ORDER_ALREADY_CLOSED)
        return result
