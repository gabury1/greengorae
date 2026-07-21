# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/ops]
# 왜 이 레이어인가: "설치 완료" 유스케이스 하나를 조율한다. 자기 비즈니스 규칙은
#   갖지 않고(완료·매장 승격 판정과 트랜잭션은 repo/도메인 몫), repo 포트를 호출한 뒤
#   그 결과(outcome)를 애플리케이션 예외로 번역하는 얇은 조정자다.
#   직접 I/O 없음 — DB 접근은 전부 WorkOrderRepository 포트를 경유한다.
# 의존 규칙: application → ports·domain 만. 어댑터·fastapi·sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import 셋이 전부 안쪽/횡단이다 — domain.models(WorkOrderCloseResult),
#   ports(WorkOrderRepository), common.error(크로스커팅). 구체 repo 구현체를 직접
#   참조하지 않고 포트 타입에만 의존하며, 어댑터·ORM·웹 프레임워크 import가 전혀 없다.
# ═══════════════════════════════════════════════════════
"""설치 완료 수동 처리 유스케이스.

설치 SOP 3단계의 "완료" 버튼을 담당한다. WorkOrderRepository 포트를 통해
작업서 완료(+ 성공 시 매장 ONBOARDING→ACTIVE 승격)를 단일 트랜잭션으로 위임하고,
repo가 돌려준 outcome을 대시보드용 AppException으로 번역한다.

협력자:
- 포트: WorkOrderRepository.complete_work_order (실제 트랜잭션·상태 전이 수행)
- 도메인: WorkOrderCloseResult (완료 결과 값객체, outcome 필드 판독)
- 크로스커팅: AppException / DashboardErrorCode (실패 outcome → HTTP 계층 에러 매핑)
"""

from uuid import UUID

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models.work_order import WorkOrderCloseResult
from app.core.ports.work_order_repository import WorkOrderRepository


class CompleteWorkOrderUsecase:
    """설치 완료 수동 처리 (설치 SOP 3단계 "완료" 버튼).

    성공 시 매장 ONBOARDING→ACTIVE 승격까지 repo가 단일 트랜잭션으로 수행.
    SCHEDULED가 아닌 작업서는 409, 없는 작업서는 404.
    """

    def __init__(self, work_order_repo: WorkOrderRepository):
        self._work_orders = work_order_repo

    def execute(self, work_order_id: UUID) -> WorkOrderCloseResult:
        result = self._work_orders.complete_work_order(work_order_id)
        # repo는 예외 대신 outcome 문자열로 실패를 알린다(판정은 repo/도메인이 소유).
        # 유스케이스는 그 결과를 웹 계층이 이해하는 도메인 에러코드로만 번역한다.
        if result.outcome == "NOT_FOUND":
            raise AppException(DashboardErrorCode.WORK_ORDER_NOT_FOUND)
        if result.outcome == "ALREADY_CLOSED":
            # SCHEDULED가 아닌(이미 닫힌/진행 불가) 작업서 → 409 계열로 매핑.
            raise AppException(DashboardErrorCode.WORK_ORDER_ALREADY_CLOSED)
        return result
