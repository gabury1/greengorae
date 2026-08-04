"""소속 목록 조회 유스케이스.

목적: 대시보드가 한 회원의 매장 소속 목록을 얻는다.
핵심 책임: 회원 부재(None)를 도메인 에러코드로 승격한다. 빈 리스트(소속 없음)와 구분한다 —
      라우터가 404 와 200 을 가르는 근거가 그 구분이다.
주의: **정본 포트를 안 쓴다.** 응답이 매장을 조인한 투영(`store_name`·`store_status`)이라
      `Membership` 엔티티로는 답이 안 되고 정렬도 얹혀 있다 — 엔티티 하나로 답할 수 없으면
      조회다(설계 §조회).
주요 협력자: MembershipQueries(소속 투영).
"""

from uuid import UUID

from app.common.error import AppException, MemberErrorCode
from app.core.application.membership.result.membership_result import MembershipResult
from app.core.ports.queries.membership_queries import MembershipQueries


class ListMembershipsUsecase:
    def __init__(self, membership_queries: MembershipQueries):
        self.membership_queries = membership_queries

    def execute(self, member_id: UUID) -> list[MembershipResult]:
        memberships = self.membership_queries.list_memberships(member_id)
        # None = 회원 자체가 없음(빈 리스트와 구분). 빈 소속은 []로 정상 반환된다.
        if memberships is None:
            raise AppException(MemberErrorCode.MEMBER_NOT_FOUND)
        return [MembershipResult.of(view) for view in memberships]
