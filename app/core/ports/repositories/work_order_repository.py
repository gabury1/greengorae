"""작업서(work order) 저장소 포트 — 정본.

목적: 매장 온보딩 설치 작업서의 생성·완료·취소를 위한 영속성 계약 정의.
핵심책임: DB 구현을 모른 채, 유스케이스가 필요로 하는 저장소 연산의 시그니처와
          트랜잭션/상태전이 불변식(단일 트랜잭션, ONBOARDING→ACTIVE 멱등 승격 등)을
          문서로 고정한다. 조인·집계 투영(목록·상세)은 여기 두지 않는다 —
          ports.queries.work_order_queries.WorkOrderQueries 소관.
주요 협력자:
  - ports.read_models.work_order (WorkOrderDetailView/CloseResultView) — 반환 read model.
  - ports.queries.work_order_queries (WorkOrderQueries) — 같은 어댑터가 함께 만족하는 조회 계약.
  - 이 포트의 구현체는 outbound 어댑터(예: SQLAlchemy 저장소)가 담당.
  - 이 포트의 소비자는 application 유스케이스가 담당.
"""

from datetime import date
from typing import Literal, Optional, Protocol
from uuid import UUID

from app.core.domain.models.ops.enums.work_order_status import WorkOrderStatus
from app.core.ports.contracts.work_order import (
    WorkOrderCloseResultView,
    WorkOrderDetailView,
)


# `close` 가 갈 수 있는 종료 상태. SCHEDULED 는 종료가 아니므로 여기 없다 —
# 타입으로 막아 두면 어댑터가 "그 외" 를 런타임에 해석할 일이 안 생긴다.
WorkOrderCloseOutcome = Literal[WorkOrderStatus.COMPLETED, WorkOrderStatus.CANCELED]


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

    def close(
        self,
        work_order_id: UUID,
        *,
        outcome: WorkOrderCloseOutcome,
    ) -> WorkOrderCloseResultView:
        """운영 측 종료 전이 — 단일 트랜잭션: SCHEDULED → outcome + 그 시각 기록.

        구 `complete_work_order`/`cancel_work_order` 를 합친 자리다. 둘은 "어느 컬럼에
        시각을 찍는가"와 "매장을 승격하는가"만 달랐고 잠금·판정·재조회는 같은 문장이었다 —
        갈라 두면 그 공통 부분이 두 벌이 되어 한쪽만 고쳐지는 자리가 된다.

        outcome=COMPLETED:
            completed_at 기록 + 매장이 ONBOARDING이면 ACTIVE로 전환(그 외 상태는 그대로
            두는 멱등 승격). 작업서 완료와 매장 승격을 한 트랜잭션에 묶어, 매장이
            ONBOARDING일 때만 ACTIVE로 올리고 그 외 상태는 건드리지 않아 재호출해도
            결과가 같다.
        outcome=CANCELED:
            canceled_at 기록. **매장 상태 불변** — 취소는 온보딩 승격의 트리거가 아니다.

        작업서가 없거나 이미 종료 상태여도 예외를 던지지 않는다 — outcome
        (NOT_FOUND/ALREADY_CLOSED)으로 반환해 호출측이 그 값으로 판정한다.
        (반환값의 `outcome` 필드는 이 인자와 다른 축이다: 인자는 "어디로 닫나",
        반환은 "닫혔나".)

        ⚠️ 반환형이 조회 투영(`WorkOrderCloseResultView`)인 것은 **정본 포트의 명시적
        예외 2건 중 하나**다(설계문서 미해결⑥). 상세를 커밋 후 조회로 밀면 "상태는
        바뀌었는데 500" 경로가 되열리기 때문에, 같은 트랜잭션 안에서 읽어 돌려준다.
        """
        ...
