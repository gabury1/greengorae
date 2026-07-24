"""설치 작업서 상세 조회 유스케이스.

목적: work_order_id로 작업서 상세(배정 장치 스냅샷 + 라이브 상태)를 조회한다.
핵심책임: 저장소 포트 호출 → 결과 없음(None)이면 도메인 에러로 승격, 있으면 그대로 전달.
주요 협력자:
  - WorkOrderRepository (포트): 상세 조회 계약, 구현은 outbound 어댑터가 주입.
  - WorkOrderDetailView (도메인 모델): 반환 값객체.
  - AppException/DashboardErrorCode (common): not-found를 표준 에러로 번역.
"""

from uuid import UUID

from app.common.error import AppException, DashboardErrorCode
from app.core.ports.read_models.work_order import WorkOrderDetailView
from app.core.ports.repositories.work_order_repository import WorkOrderRepository


class GetWorkOrderDetailUsecase:
    """설치 작업서 상세 — 장치 목록(배정 스냅샷 + 라이브 상태) 포함."""

    def __init__(self, work_order_repository: WorkOrderRepository):
        # 구체 저장소가 아닌 포트 타입으로 주입받아 의존성 역전 유지.
        self._work_orders = work_order_repository

    def execute(self, work_order_id: UUID) -> WorkOrderDetailView:
        detail = self._work_orders.get_work_order_detail(work_order_id)
        # 저장소가 None을 돌려주는 건 정상 흐름(미존재)이므로,
        # 여기서 도메인 에러로 승격해 상위(어댑터)가 404 등으로 번역하게 한다.
        if detail is None:
            raise AppException(DashboardErrorCode.WORK_ORDER_NOT_FOUND)
        return detail
