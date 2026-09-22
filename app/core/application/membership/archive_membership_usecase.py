"""application · Usecase — 관리자가 회원을 매장에서 뗀다. 물리 삭제가 아니라 상태 전이라 되돌릴 수 있다."""

from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, MembershipErrorCode
from app.core.application.membership.result.membership_result import MembershipResult
from app.core.domain.models.member.enums.membership_status import MembershipStatus

from app.core.ports.queries.membership_queries import MembershipQueries
from app.core.ports.repositories.membership_repository import MembershipRepository


class ArchiveMembershipUsecase:
    def __init__(
        self,
        membership_repository: MembershipRepository,
        membership_queries: MembershipQueries,
        *,
        clock=utc_now,
    ):
        self.membership_repository = membership_repository
        self.membership_queries = membership_queries
        self.clock = clock

    def execute(self, *, member_id: UUID, membership_id: UUID) -> MembershipResult:
        """그 소속을 보관으로 옮긴다. 상태 전이라 되돌릴 수 있다.

        1. 보관 요청을 엔티티 행위로 옮겨 정본 U 슬롯에 넘긴다.
        2. 커밋 뒤 투영을 읽어 결과로 옮긴다.

        `archive()` 를 직접 부르지 않고 `change(status=...)` 를 지나는 이유는 PATCH 경로와
        **같은 갈래**를 타게 하기 위해서다 — 이미 보관된 소속에 다시 보내도 200 인 멱등
        계약이 `archive()` 에는 없다(그쪽은 `MEMBERSHIP_CONFLICT` 다).

        Args:
            member_id: 인가 경계. 저장소가 락 술어에 함께 걸어, 남의 소속을 오조작하는
                요청이 프로세스 안까지 들어오지 않는다.
            membership_id: 보관할 소속.
        Returns:
            매장 이름·상태를 조인한 소속 결과.
        Raises:
            AppException: 그 (회원, 소속) 짝이 없으면 `MEMBERSHIP_NOT_FOUND`. 이 보관이
                매장에 활성 owner 를 하나도 안 남기면 `LAST_OWNER_FORBIDDEN` —
                둘 다 U 의 저장 시점 불변식이 같은 트랜잭션에서 던진다.
        """
        now = self.clock()
        membership = self.membership_repository.update(
            member_id=member_id,
            membership_id=membership_id,
            mutate=lambda membership: membership.change(now=now, status=MembershipStatus.ARCHIVED.value),
        )
        view = self.membership_queries.find_membership(membership.id)
        if view is None:
            raise AppException(MembershipErrorCode.MEMBERSHIP_NOT_FOUND)
        return MembershipResult.of(view)
