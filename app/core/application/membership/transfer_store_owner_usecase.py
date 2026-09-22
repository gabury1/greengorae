"""application · Usecase — 관리자가 그 매장의 owner 자리를 지정한 회원에게 준다."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.common.clock import utc_now
from app.common.error import AppException, MembershipErrorCode
from app.core.application.membership.result.membership_result import MembershipResult
from app.core.domain.services.membership.membership_grant_service import MembershipGrantService

from app.core.ports.queries.membership_queries import MembershipQueries


class OwnerTransferResult(BaseModel):
    """소유권 이전 한 건이 응용을 떠나는 모양."""

    # 응답 본문 그 자체다 — 라우터가 이 타입을 `response_model` 로 선언하고 통과시킨다.
    model_config = ConfigDict(frozen=True)

    store_id: UUID  # 소유권이 옮겨간 매장
    owner: MembershipResult  # 새 owner 의 소속 투영(매장 이름·상태 포함)
    # 기존 owner. **오늘은 항상 None 이다** — 강등이 이 연산 범위 밖이고(스키마상 다중 owner
    # 허용) 필드는 API 계약상 유지한다. 채우려면 강등을 먼저 정해야 한다.
    previous_owner: MembershipResult | None


class TransferStoreOwnerUsecase:
    """지정한 회원에게 매장 owner 자리를 준다."""

    def __init__(
        self,
        membership_grant_service: MembershipGrantService,
        membership_queries: MembershipQueries,
        *,
        clock=utc_now,
    ):
        self.membership_grant_service = membership_grant_service
        self.membership_queries = membership_queries
        self.clock = clock

    def execute(self, *, store_id: UUID, member_id: UUID) -> OwnerTransferResult:
        """그 매장의 owner 자리를 이 회원에게 준다. 소속이 없으면 만들고, 있으면 승격한다.

        1. 승격 규칙을 돌린다 — 신규·재활성·역할 변경의 갈래는 그 안이다.
        2. 투영을 읽고, `previous_owner` 를 비운 채 결과로 세운다.

        Args:
            store_id: 소유권을 옮길 매장.
            member_id: 새 owner 가 될 회원.
        Returns:
            새 owner 의 소속 투영. `previous_owner` 는 **오늘 항상 `None`** 이다
                (기존 owner 를 강등하지 않는다 — 모듈 docstring).
        Raises:
            AppException: 회원·매장이 없거나 매장이 비운영이면 쓰는 갈래에서 저장 시점
                불변식이 던진다. 이미 owner·active 인 승격은 전이가 없어 그 게이트를
                안 지난다(`MembershipGrantService` 의 "선행 게이트는 쓰는 갈래에만" 항).
        """
        owner = self.membership_grant_service.promote_to_owner(
            member_id=member_id,
            store_id=store_id,
            now=self.clock(),
        )
        view = self.membership_queries.find_membership(owner.id)
        if view is None:
            raise AppException(MembershipErrorCode.MEMBERSHIP_NOT_FOUND)

        return OwnerTransferResult(
            store_id=store_id,
            # 쓰기 슬롯이 자기 트랜잭션으로 이미 커밋한 뒤의 읽기다 — 조회 포트는 자기
            # 세션을 열어 합류하지 않으므로 순서가 뒤집히면 방금 쓴 행이 안 보인다.
            owner=MembershipResult.of(view),
            # 기존 owner 강등은 이 연산 범위 밖(스키마상 다중 owner 허용) → 표기하지 않는다.
            previous_owner=None,
        )
