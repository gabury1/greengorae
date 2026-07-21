# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/ops]
# 왜 이 레이어인가: 단일 유스케이스(작업서 상세 조회)를 완성하는 조율자다.
#   자기 비즈니스 규칙은 없고, WorkOrderRepository 포트로 데이터를 끌어와
#   없으면 도메인 에러로 번역해 반환할 뿐이다. 직접 I/O(DB/HTTP) 없이 포트 경유만 한다.
# 의존 규칙: application → ports·domain 만 import. 어댑터/fastapi/sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import는 common.error(크로스커팅), domain.models(WorkOrderDetail),
#   ports.work_order_repository(계약)뿐 — 구체 어댑터/인프라 참조 0, 저장소는 포트 타입으로만 주입받음.
# ═══════════════════════════════════════════════════════
"""설치 작업서 상세 조회 유스케이스.

목적: work_order_id로 작업서 상세(배정 장치 스냅샷 + 라이브 상태)를 조회한다.
핵심책임: 저장소 포트 호출 → 결과 없음(None)이면 도메인 에러로 승격, 있으면 그대로 전달.
주요 협력자:
  - WorkOrderRepository (포트): 상세 조회 계약, 구현은 outbound 어댑터가 주입.
  - WorkOrderDetail (도메인 모델): 반환 값객체.
  - AppException/DashboardErrorCode (common): not-found를 표준 에러로 번역.
"""

from uuid import UUID

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models.work_order import WorkOrderDetail
from app.core.ports.work_order_repository import WorkOrderRepository


class GetWorkOrderDetailUsecase:
    """설치 작업서 상세 — 장치 목록(배정 스냅샷 + 라이브 상태) 포함."""

    def __init__(self, work_order_repo: WorkOrderRepository):
        # 구체 저장소가 아닌 포트 타입으로 주입받아 의존성 역전 유지.
        self._work_orders = work_order_repo

    def execute(self, work_order_id: UUID) -> WorkOrderDetail:
        detail = self._work_orders.get_work_order_detail(work_order_id)
        # 저장소가 None을 돌려주는 건 정상 흐름(미존재)이므로,
        # 여기서 도메인 에러로 승격해 상위(어댑터)가 404 등으로 번역하게 한다.
        if detail is None:
            raise AppException(DashboardErrorCode.WORK_ORDER_NOT_FOUND)
        return detail
