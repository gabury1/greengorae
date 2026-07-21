# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/ops]
# 왜 이 레이어인가: 설치 작업서(WorkOrder) 전역 목록 조회라는 단일 유스케이스를
#   조율만 한다. 자체 비즈니스 규칙이 없고, 필터/limit 인자를 포트에 그대로 위임한다.
#   저장소 접근은 WorkOrderRepository 포트를 통해서만 하며 DB/ORM을 직접 만지지 않는다.
# 의존 규칙: application → (ports, domain) 만 import. adapters·fastapi·sqlalchemy 직접 참조 금지.
# 경계 점검: ✅ import가 domain.models.work_order(도메인 모델)와 ports.work_order_repository
#   (포트 계약)뿐이다. 구체 저장소 클래스가 아니라 포트 타입에만 의존(의존성 역전 준수),
#   I/O는 self._work_orders 포트 호출로만 발생 — 어댑터/인프라 직접 참조 없음.
# ═══════════════════════════════════════════════════════
"""설치 작업서 전역 목록 조회 유스케이스.

목적: 상태(status)·매장(store_id) 필터와 limit을 받아 작업서 요약 목록을 돌려준다.
핵심책임: 입력 필터를 포트에 위임하는 얇은 조정자 — 판정/가공 로직 없음.
주요 협력자:
  - WorkOrderRepository (포트): 실제 조회는 이 계약 뒤의 아웃바운드 어댑터가 수행.
  - WorkOrderSummary (도메인 모델): 반환 요약 값객체.
"""

from typing import Optional
from uuid import UUID

from app.core.domain.models.work_order import WorkOrderSummary
from app.core.ports.work_order_repository import WorkOrderRepository


class ListWorkOrdersUsecase:
    """설치 작업서 전역 목록 — 상태/매장 필터 + limit."""

    def __init__(self, work_order_repo: WorkOrderRepository):
        # 구체 구현이 아닌 포트를 주입받아 보관 — 어느 어댑터가 오든 이 유스케이스는 불변.
        self._work_orders = work_order_repo

    def execute(
        self,
        status: Optional[str],
        store_id: Optional[UUID],
        limit: int = 50,  # 기본 상한 50 — 무제한 조회로 응답 폭주 방지
    ) -> list[WorkOrderSummary]:
        # 필터·상한을 그대로 포트에 전달만 함. 규칙 판정 없이 조회 위임하는 유스케이스 본질.
        return self._work_orders.list_work_orders(status=status, store_id=store_id, limit=limit)
