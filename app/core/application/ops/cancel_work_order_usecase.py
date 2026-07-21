# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/ops]
# 왜 이 레이어인가: 단일 유스케이스(설치 작업서 취소)를 조율만 한다. WorkOrderRepository 포트로
#   취소를 위임하고, 포트가 돌려준 outcome을 도메인 에러코드로 번역해 실패를 알린다. 자기만의
#   비즈니스 규칙(취소 가능 여부 판정)은 포트/도메인 뒤에 두고, DB 접근도 포트 경유로만 한다.
# 의존 규칙: application → ports·domain(+common)만. 어댑터·fastapi·sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import가 common.error(크로스커팅)·domain.models.work_order(도메인)·
#   ports.work_order_repository(포트)뿐. 구체 리포지토리 구현이 아니라 포트 타입만 주입받아 인프라를
#   모른다. 어댑터/프레임워크 참조 없음.
# ═══════════════════════════════════════════════════════
"""설치 작업서 취소 유스케이스.

핵심 책임: work_order_id로 SCHEDULED 상태의 작업서를 취소하되, 매장 운영 상태는 손대지 않는다.
포트가 반환한 outcome(NOT_FOUND / ALREADY_CLOSED / 성공)을 대시보드 에러코드로 매핑한다.
주요 협력자:
- WorkOrderRepository(포트): 실제 취소 수행 및 outcome 산출을 위임받는 driven 계약.
- WorkOrderCloseResult(도메인): 취소 결과를 담아 호출자에게 돌려주는 값.
- AppException / DashboardErrorCode(common): 실패를 프레젠테이션 계층으로 올리는 크로스커팅 에러 통로.
"""

from uuid import UUID

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models.work_order import WorkOrderCloseResult
from app.core.ports.work_order_repository import WorkOrderRepository


class CancelWorkOrderUsecase:
    """설치 작업서 취소 — 매장 상태는 건드리지 않는다.

    SCHEDULED가 아닌 작업서는 409, 없는 작업서는 404.
    """

    def __init__(self, work_order_repo: WorkOrderRepository):
        self._work_orders = work_order_repo

    def execute(self, work_order_id: UUID) -> WorkOrderCloseResult:
        # 취소 판정·수행은 포트 뒤로 위임. 유스케이스는 결과 outcome을 에러코드로 번역만 한다.
        result = self._work_orders.cancel_work_order(work_order_id)
        # NOT_FOUND → 404: 없는 작업서.
        if result.outcome == "NOT_FOUND":
            raise AppException(DashboardErrorCode.WORK_ORDER_NOT_FOUND)
        # ALREADY_CLOSED → 409: SCHEDULED가 아니라 이미 종료/취소된 상태라 취소 불가.
        if result.outcome == "ALREADY_CLOSED":
            raise AppException(DashboardErrorCode.WORK_ORDER_ALREADY_CLOSED)
        return result
