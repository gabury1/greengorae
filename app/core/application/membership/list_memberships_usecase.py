"""application · Usecase — 대시보드가 한 회원의 매장 소속 목록을 얻는다.

핵심 책임: 회원 부재를 도메인 에러코드로 승격하고, 소속 투영을 결과로 옮긴다.
주의: **소속 목록은 정본 포트를 안 쓴다.** 응답이 매장을 조인한 투영
      (`store_name`·`store_status`)이라 `Membership` 엔티티로는 답이 안 되고 정렬도 얹혀
      있다 — 엔티티 하나로 답할 수 없으면 조회다(설계 §조회).
주요 협력자: MemberRepository(존재 판정), MembershipQueries(소속 투영).

NOTE **존재 판정이 여기로 왔다**(2026-08-04). 전에는 조회 포트가 `select 1 from members`
로 확인해 회원 부재를 `None` 으로 갈라 돌려줬는데, 그 구분을 실제로 쓰는 소비자는 넷 중
**여기 하나뿐**이었다. 나머지 셋(단건 조회·수정·정지)은 이미 회원을 손에 든 채 불러
`or []` 로 그 답을 버렸다 — 답을 안 쓰는 질문이 매 요청 SQL 한 문장이었다.

판정을 옮겨도 여기 문장 수는 그대로다(존재 확인 + 목록 = 둘). 다른 셋이 하나씩 줄어든다.
"""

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
