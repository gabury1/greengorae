"""작업서(work order) 조회 포트 — 엔티티 하나로 답할 수 없는 투영만 진다.

목적: 설치 작업서를 매장·장치와 조인해 한 덩이로 내는 화면 전용 투영의 계약 정의.
핵심책임: 정본 포트(`ports.repositories.work_order_repository.WorkOrderRepository`)가
          작업서의 생성·완료·취소 같은 상태 변경을 지는 자리라면, 여기는 작업서 본체만으로는
          답할 수 없는 것만 진다 — 매장명 조인, 장치 목록 조인, 장치 수 집계.
주요 협력자:
  - app.core.ports.contracts.work_order (WorkOrderDetailView/SummaryView) — 반환 read model.
  - domain.models.ops.enums.work_order_status (WorkOrderStatus) — 상태 필터 입력 값.
  - 구현체는 PostgresWorkOrderQueries(outbound 어댑터) — 정본 구현(PostgresWorkOrderRepository)과
    파일이 갈려 있다(import-linter 독립성 계약이 파일 단위라 서로 import 하지 않는다).
  - 이 포트의 소비자는 application 유스케이스가 담당.
"""

from typing import Optional, Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.ops.enums.work_order_status import WorkOrderStatus
from app.core.ports.contracts.work_order import (
    WorkOrderDetailView,
    WorkOrderSummaryView,
)


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class WorkOrderQueries(Protocol):
    """작업서 조회 계약 — 조인·집계 투영만 담는다."""

    def list_work_orders(
        self,
        status: Optional[WorkOrderStatus] = None,
        store_id: Optional[UUID] = None,
        limit: int = 50,
    ) -> list[WorkOrderSummaryView]:
        """작업서 목록을 status·store_id로 선택 필터링해 요약(Summary)으로 반환."""
        ...

    def get_work_order_detail(self, work_order_id: UUID) -> Optional[WorkOrderDetailView]:
        """작업서 상세(장치 스냅샷 + 라이브 상태)를 조회. 미존재면 None 반환."""
        ...
