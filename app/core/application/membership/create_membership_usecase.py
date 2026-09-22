"""application · Usecase — 관리자가 회원을 매장에 붙인다. 보관된 소속이 있으면 되살린다."""

from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, MembershipErrorCode
from app.core.application.membership.result.membership_result import MembershipResult
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.services.membership.membership_grant_service import MembershipGrantService

from app.core.ports.queries.membership_queries import MembershipQueries


class CreateMembershipUsecase:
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

    def execute(
        self,
        *,
        member_id: UUID,
        store_id: UUID,
        store_role: StoreRole,
    ) -> MembershipResult:
        """회원을 매장에 붙인다. 보관된 소속이 있으면 되살리고, 활성이면 멱등이다.

        1. 트랜잭션을 열고 부여 규칙을 돌린다 — 신규·재활성·멱등의 갈래는 그 안에 있다.
        2. **커밋 뒤** 투영을 읽어 결과로 옮긴다(모듈 docstring 의 순서).

        Args:
            member_id: 붙일 회원.
            store_id: 붙일 매장.
            store_role: 부여할 역할. 이미 활성이고 같으면 쓰지 않고, 다르면 덮어쓴다.
        Returns:
            매장 이름·상태를 조인한 소속 결과.
        Raises:
            AppException: 회원·매장이 없거나 매장이 비운영이면 쓰는 갈래에서 저장 시점
                불변식이 던진다. 쓰지 않는 갈래(멱등 반환)는 그 게이트를 안 지난다.
        """
        membership = self.membership_grant_service.grant(
            member_id=member_id,
            store_id=store_id,
            role=StoreRole(store_role),
            now=self.clock(),
        )
        # 블록 **밖**이다 — 조회 포트가 자기 세션을 여니 커밋 전에 읽으면 방금 쓴 행이
        # 안 보인다. 이 줄을 위 블록 안으로 들이지 마라(모듈 docstring 의 NOTE).
        view = self.membership_queries.find_membership(membership.id)
        if view is None:
            raise AppException(MembershipErrorCode.MEMBERSHIP_NOT_FOUND)
        return MembershipResult.of(view)
