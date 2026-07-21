# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Ports · 계약   [폴더: ports]
# 왜 이 레이어인가: 작업서(work order) 저장소가 제공해야 할 연산을 Protocol로
#   '정의'만 한다(create/list/get/complete/cancel). 구현체 없이 시그니처와
#   docstring으로 계약(트랜잭션 경계·상태전이 규칙)만 선언 — 애플리케이션이
#   이 인터페이스에 의존하고 실제 DB 어댑터가 이를 구현하는 의존성 역전의 축.
# 의존 규칙: ports는 순수 계약 — domain 모델만 참조, 인프라(sqlalchemy/fastapi)·adapters 참조 금지.
# 경계 점검: ✅ import는 표준 라이브러리(datetime/typing/uuid)와 domain.models.work_order뿐.
#   구체 구현·ORM·프레임워크 참조 0. 순수 Protocol 계약으로 경계 준수.
# ═══════════════════════════════════════════════════════
"""작업서(work order) 저장소 포트.

목적: 매장 온보딩 설치 작업서의 생성·조회·완료·취소를 위한 영속성 계약 정의.
핵심책임: DB 구현을 모른 채, 유스케이스가 필요로 하는 저장소 연산의 시그니처와
          트랜잭션/상태전이 불변식(단일 트랜잭션, ONBOARDING→ACTIVE 멱등 승격 등)을
          문서로 고정한다.
주요 협력자:
  - domain.models.work_order (WorkOrderDetail/Summary/CloseResult) — 반환 값 객체.
  - 이 포트의 구현체는 outbound 어댑터(예: SQLAlchemy 저장소)가 담당.
  - 이 포트의 소비자는 application 유스케이스가 담당.
"""

from datetime import date
from typing import Optional, Protocol
from uuid import UUID

from app.core.domain.models.work_order import (
    WorkOrderCloseResult,
    WorkOrderDetail,
    WorkOrderSummary,
)


class WorkOrderRepository(Protocol):
    def create_work_order(
        self,
        store_id: UUID,
        installer_name: str,
        installer_phone: Optional[str],
        scheduled_date: date,
        note: Optional[str],
        hub_ids: list[UUID],
        node_ids: list[UUID],
    ) -> WorkOrderDetail:
        # 작업서와 대상 장치(허브/노드) 조인을 '단일 트랜잭션'으로 묶는 계약 —
        # 설치 대상 스냅샷이 부분 저장되어 반쪽 작업서가 생기는 걸 막는다.
        """작업서 + 장치 조인(스냅샷 포함)을 단일 트랜잭션으로 INSERT."""
        ...

    def list_work_orders(
        self,
        status: Optional[str] = None,
        store_id: Optional[UUID] = None,
        limit: int = 50,
    ) -> list[WorkOrderSummary]: ...

    def get_work_order_detail(self, work_order_id: UUID) -> Optional[WorkOrderDetail]: ...

    def complete_work_order(self, work_order_id: UUID) -> WorkOrderCloseResult:
        # 작업서 완료와 매장 승격을 한 트랜잭션에 묶는 규칙. 매장이 ONBOARDING일 때만
        # ACTIVE로 올리고 그 외 상태는 건드리지 않아, 재호출해도 결과가 같은 멱등 전이.
        """단일 트랜잭션: SCHEDULED → COMPLETED + completed_at 기록,
        매장이 ONBOARDING이면 ACTIVE로 전환(그 외 상태는 그대로 두는 멱등 승격)."""
        ...

    def cancel_work_order(self, work_order_id: UUID) -> WorkOrderCloseResult:
        # 완료와 대칭이되 매장 상태는 절대 바꾸지 않는다 — 취소는 온보딩 승격의 트리거가 아님.
        """단일 트랜잭션: SCHEDULED → CANCELED + canceled_at 기록. 매장 상태 불변."""
        ...
