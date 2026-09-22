"""application · Usecase — 관리자가 회원의 접근을 막는다(관계는 유지, 문만 잠근다)."""

from uuid import UUID

from app.common.clock import utc_now
from app.core.application.member.result.member_detail_result import MemberDetailResult
from app.core.ports.queries.membership_queries import MembershipQueries
from app.core.ports.repositories.member_repository import MemberRepository


class SuspendMemberUsecase:
    def __init__(
        self,
        member_repository: MemberRepository,
        membership_queries: MembershipQueries,
        *,
        clock=utc_now,
    ):
        self.member_repository = member_repository
        self.membership_queries = membership_queries
        self.clock = clock

    def execute(self, *, member_id: UUID) -> MemberDetailResult:
        """회원 한 명의 접근을 막는다.

        1. 정본 U 로 대상을 잠그고 엔티티 전이(`suspend`)를 먹인다. 대상 부재·전이 불가·
           마지막 owner 는 그 슬롯과 엔티티가 각각 거절한다.
        2. 소속 투영을 읽어 결과로 조립한다.

        Args:
            member_id: 정지할 회원.
        Returns:
            정지된 회원 + 소속 투영.
        Raises:
            AppException: 회원이 없으면 `MEMBER_NOT_FOUND`, 갈 수 없는 전이면
                `MEMBER_STATUS_TRANSITION_FORBIDDEN`, 어느 매장의 마지막 owner 면
                `LAST_OWNER_FORBIDDEN`.
        """
        now = self.clock()

        # 1 정본 U 로 대상을 잠그고 엔티티 전이(suspend)를 먹인다. 대상 부재는 U 슬롯이
        #   MEMBER_NOT_FOUND 로 던진다(정본 규약 `-> E`) — 별도 None 가드를 두지 않는다.
        member = self.member_repository.update(member_id, lambda entity: entity.suspend(now=now))

        # 2 소속 투영을 읽어 결과로 조립한다.
        memberships = self.membership_queries.list_memberships(member_id)
        return MemberDetailResult.of(member, memberships)
