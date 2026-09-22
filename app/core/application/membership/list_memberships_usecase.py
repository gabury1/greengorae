"""application · Usecase — 대시보드가 한 회원의 매장 소속 목록을 얻는다."""

from uuid import UUID

from app.common.error import AppException, MemberErrorCode
from app.core.application.membership.result.membership_result import MembershipResult
from app.core.ports.queries.membership_queries import MembershipQueries
from app.core.ports.repositories.member_repository import MemberRepository


class ListMembershipsUsecase:
    def __init__(self, member_repository: MemberRepository, membership_queries: MembershipQueries):
        self.member_repository = member_repository
        self.membership_queries = membership_queries

    def execute(self, *, member_id: UUID) -> list[MembershipResult]:
        """그 회원의 소속 목록.

        1. 회원이 있는지 정본에 묻는다. 없으면 404 로 올린다.
        2. 소속 투영을 읽어 결과로 옮긴다.

        **없는 회원과 소속 없는 회원을 가른다** — 전자는 404, 후자는 빈 목록에 200 이다.
        그 구분이 없으면 오타 난 id 가 "소속이 없는 회원"으로 조용히 보인다.

        Args:
            member_id: 소속을 조회할 회원.
        Returns:
            매장을 조인한 소속 목록. 소속이 없으면 빈 리스트.
        Raises:
            AppException: 회원이 없으면 `MEMBER_NOT_FOUND`.
        """
        if self.member_repository.find(member_id) is None:
            raise AppException(MemberErrorCode.MEMBER_NOT_FOUND)
        views = self.membership_queries.list_memberships(member_id)
        return [MembershipResult.of(view) for view in views]
