"""application · Usecase — 대시보드가 회원 한 명의 상세(소속 목록 포함)를 얻는다.

회원 부재(None)를 도메인 에러코드로 승격하고, 엔티티와 소속 투영을 하나의 결과로 합친다.

- `MemberRepository`(정본)에서 회원을 조회하고, 없으면 도메인 에러코드로 승격한다.
- `MembershipQueries`(소속 투영)를 함께 읽는다 — 응답의 `memberships` 는 매장을 조인한
  투영이라 `Membership` 엔티티로는 답이 안 된다(엔티티에 `store_name`·`store_status` 가
  없다).
"""

from uuid import UUID

from app.common.error import AppException, MemberErrorCode
from app.core.application.member.result.member_detail_result import MemberDetailResult
from app.core.ports.queries.membership_queries import MembershipQueries
from app.core.ports.repositories.member_repository import MemberRepository


class GetMemberUsecase:
    def __init__(self, member_repository: MemberRepository, membership_queries: MembershipQueries):
        self.member_repository = member_repository
        self.membership_queries = membership_queries

    def execute(self, *, member_id: UUID) -> MemberDetailResult:
        """회원 한 명의 상세를 돌려준다.

        1. 정본에서 회원을 되살린다. 없으면 도메인 에러코드로 승격한다.
        2. 소속 투영을 읽어 결과로 합친다.

        Args:
            member_id: 조회할 회원.
        Returns:
            회원 + 소속 투영.
        Raises:
            AppException: 회원이 없으면 `MEMBER_NOT_FOUND`.
        """
        # 1 정본에서 회원을 되살린다. 없으면 도메인 에러코드로 승격한다.
        member = self.member_repository.find(member_id)
        if member is None:
            raise AppException(MemberErrorCode.MEMBER_NOT_FOUND)

        # 2 소속 투영을 읽어 결과로 합친다.
        memberships = self.membership_queries.list_memberships(member_id)
        return MemberDetailResult.of(member, memberships)
