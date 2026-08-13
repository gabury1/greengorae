"""application · Usecase — 설치 작업서 전역 목록 조회.

상태·매장 필터와 상한을 받아 요약 목록을 낸다. 판정도 가공도 없다 — 필터를 그대로 조회
포트에 넘기고, 돌아온 투영을 채널 밖 모양으로 옮겨 담는 것이 전부다.

- 반환 모양(`WorkOrderSummaryResult`)이 이 파일에 함께 사는 것은 **돌려주는 usecase 가
  하나뿐**이기 때문이다. 둘째가 생기면 `result/` 로 뺀다.
- HACK **`limit` 으로 자르기만 하고 "더 있다"를 안 알려준다.** 이 레포의 목록은 셋 중
  하나인데(커서 `{items, next_cursor}` · 총계 `{items, total}` · 전량 생 `list[...]`),
  이 슬롯만 `limit` 을 받으면서 봉투가 없다 — 50건을 받은 클라이언트는 그게 전부인지
  잘린 것인지 모른다. 로그성으로 쌓이는 목록이라 제 모양은 커서 쪽이다.
  **지금 두는 이유**: 프로덕션 작업서가 0행이라 잘릴 것이 없다. 감싸려면 wire 가 배열에서
  객체로 바뀌어 대시보드 FE 두 자리(`lib/api/index.ts` 의 `BeWorkOrderSummary[]`)를 함께
  고쳐야 한다. 한 매장 작업서가 `limit` 에 닿기 시작하면 그때 커서로 붙인다.
"""

from datetime import date, datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.core.domain.models.ops.enums.work_order_status import WorkOrderStatus
from app.core.ports.contracts.work_order import WorkOrderSummaryView
from app.core.ports.queries.work_order_queries import WorkOrderQueries


class WorkOrderSummaryResult(BaseModel):
    """작업서 목록 한 줄 — 짝인 `WorkOrderDetailResult` 와 달리 장치를 수로만 답한다.

    NOTE 필드 이름과 **선언 순서**가 계약이다. 라우터가 `success()` 로 통과시키고 wire
    스냅샷 `dashboard_list_work_orders` 가 그 바이트를 그대로 박제한다.
    """

    # 응답 본문의 항목 그 자체다 — 라우터가 이 목록을 그대로 통과시킨다.
    model_config = ConfigDict(frozen=True)

    id: UUID  # 작업서 uuid7
    store_id: UUID  # 설치 대상 매장
    installer_name: str  # 설치 기사 이름. 공백만일 수 없고 100자 이하
    installer_phone: Optional[str]  # 설치 기사 연락처, 32자 이하. 안 받았으면 None
    scheduled_date: date  # 방문 예정일(YYYY-MM-DD). 목록 1차 정렬 키다
    status: WorkOrderStatus  # SCHEDULED | COMPLETED | CANCELED
    note: Optional[str]  # 설치 메모, 500자 이하. 없으면 None
    completed_at: Optional[datetime]  # 완료 처리 시각(UTC). COMPLETED 가 아니면 None
    canceled_at: Optional[datetime]  # 취소 처리 시각(UTC). CANCELED 가 아니면 None
    # 생성 시각(UTC, DB 시계)이자 목록 2차 정렬 키. 비는 경로는 실제로 없고, 투영이 Optional 이라 모양만 따라간다.
    created_at: Optional[datetime]
    store_name: str  # `store_id` 매장의 표시 이름 — 조인으로 얻는다
    device_count: int  # 배정 장치 수(허브+노드). 상세의 `devices` 길이와 같다

    @classmethod
    def of(cls, view: WorkOrderSummaryView) -> "WorkOrderSummaryResult":
        """조회 투영에서 옮긴다 — 투영이 문자열로 실어 온 상태가 여기서 어휘로 좁혀진다."""
        return cls(
            id=view.id,
            store_id=view.store_id,
            installer_name=view.installer_name,
            installer_phone=view.installer_phone,
            scheduled_date=view.scheduled_date,
            status=view.status,
            note=view.note,
            completed_at=view.completed_at,
            canceled_at=view.canceled_at,
            created_at=view.created_at,
            store_name=view.store_name,
            device_count=view.device_count,
        )


class ListWorkOrdersUsecase:
    """설치 작업서 전역 목록 — 상태/매장 필터 + limit."""

    def __init__(self, work_order_queries: WorkOrderQueries):
        self.work_order_queries = work_order_queries

    def execute(
        self,
        *,
        status: Optional[WorkOrderStatus],
        store_id: Optional[UUID],
        limit: int = 50,  # 기본 상한 50 — 무제한 조회로 응답 폭주 방지
    ) -> list[WorkOrderSummaryResult]:
        """필터에 걸린 작업서 요약을 한 페이지 낸다.

        1. 필터·상한을 그대로 `WorkOrderQueries.list_work_orders` 에 넘긴다
        2. 돌아온 요약 투영을 `WorkOrderSummaryResult` 목록으로 옮겨 담는다

        Args:
            status: 상태 필터. None 이면 전 상태.
            store_id: 매장 필터. None 이면 전 매장.
            limit: 최대 건수. 넘기지 않으면 50.
        Returns:
            예정일·생성순으로 정렬된 요약 목록. 걸리는 것이 없으면 빈 리스트.
        """

        # 1 필터와 상한을 그대로 포트에 넘긴다 — 여기서 거르거나 자르지 않는다.
        summaries = self.work_order_queries.list_work_orders(
            status=status,
            store_id=store_id,
            limit=limit,
        )

        # 2 채널 밖 모양으로 옮겨 담는다.
        return [WorkOrderSummaryResult.of(summary) for summary in summaries]
