"""작업서(work order) 저장소 포트.

목적: 매장 온보딩 설치 작업서의 생성·조회·완료·취소를 위한 영속성 계약 정의.
핵심책임: DB 구현을 모른 채, 유스케이스가 필요로 하는 저장소 연산의 시그니처와
          트랜잭션/상태전이 불변식(단일 트랜잭션, ONBOARDING→ACTIVE 멱등 승격 등)을
          문서로 고정한다.
주요 협력자:
  - ports.read_models.work_order (WorkOrderDetailView/SummaryView/CloseResultView) — 반환 read model.
  - domain.models.ops.enums.work_order_status (WorkOrderStatus) — 상태 필터 입력 값.
  - 이 포트의 구현체는 outbound 어댑터(예: SQLAlchemy 저장소)가 담당.
  - 이 포트의 소비자는 application 유스케이스가 담당.
"""

from datetime import date
from typing import Optional, Protocol
from uuid import UUID

from app.core.domain.models.ops.enums.work_order_status import WorkOrderStatus
from app.core.ports.contracts.work_order import (
    WorkOrderCloseResultView,
    WorkOrderDetailView,
    WorkOrderSummaryView,
)


class WorkOrderRepository(Protocol):
    """작업서 저장소 계약. 각 변경 연산은 단일 트랜잭션으로 원자적으로 수행된다."""

    def create_work_order(
        self,
        store_id: UUID,
        installer_name: str,
        installer_phone: Optional[str],
        scheduled_date: date,
        note: Optional[str],
        hub_ids: list[UUID],
        node_ids: list[UUID],
    ) -> WorkOrderDetailView:
        """작업서 + 장치 조인(스냅샷 포함)을 단일 트랜잭션으로 INSERT.

        작업서와 대상 장치(허브/노드) 조인을 단일 트랜잭션으로 묶어,
        설치 대상 스냅샷이 부분 저장되어 반쪽 작업서가 생기는 걸 막는다.

        Raises:
            AppException(DeviceErrorCode.HUB_NOT_FOUND): hub_ids 중 하나가 매장 검증 이후
                (동시 삭제 등으로) 더 이상 존재하지 않을 때 — 전체가 롤백된다.
            AppException(DeviceErrorCode.NODE_NOT_FOUND): node_ids 중 하나가 같은 이유로
                존재하지 않을 때 — 전체가 롤백된다.
        """
        ...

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

    def complete_work_order(self, work_order_id: UUID) -> WorkOrderCloseResultView:
        """단일 트랜잭션: SCHEDULED → COMPLETED + completed_at 기록,
        매장이 ONBOARDING이면 ACTIVE로 전환(그 외 상태는 그대로 두는 멱등 승격).

        작업서 완료와 매장 승격을 한 트랜잭션에 묶어, 매장이 ONBOARDING일 때만
        ACTIVE로 올리고 그 외 상태는 건드리지 않아 재호출해도 결과가 같다.

        작업서가 없거나 이미 종료 상태여도 예외를 던지지 않는다 — outcome
        (NOT_FOUND/ALREADY_CLOSED)으로 반환해 호출측이 그 값으로 판정한다.
        """
        ...

    def cancel_work_order(self, work_order_id: UUID) -> WorkOrderCloseResultView:
        """단일 트랜잭션: SCHEDULED → CANCELED + canceled_at 기록. 매장 상태 불변.

        완료와 대칭이되 매장 상태는 절대 바꾸지 않는다 — 취소는 온보딩 승격의 트리거가 아니다.

        작업서가 없거나 이미 종료 상태여도 예외를 던지지 않는다 — outcome
        (NOT_FOUND/ALREADY_CLOSED)으로 반환해 호출측이 그 값으로 판정한다.
        """
        ...
