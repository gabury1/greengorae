"""회원 단건 조회 유스케이스.

목적: 대시보드가 회원 한 명의 상세(소속 목록 포함)를 얻는다.
핵심 책임: 회원 부재(None)를 도메인 에러코드로 승격하고, 엔티티와 소속 투영을 화면 계약으로
      합친다.
주의: 응답의 `memberships` 는 매장을 조인한 투영이라 `Membership` 엔티티로는 답이 안 된다
      (엔티티에 `store_name`·`store_status` 가 없다) — 그래서 정본 R 과 조회 포트를 함께 쓴다.
주요 협력자: MemberRepository(정본 R), MembershipQueries(소속 투영).
"""

from uuid import UUID

from app.common.error import AppException, MemberErrorCode
from app.core.ports.contracts.member import DashboardMember, dashboard_member_of
from app.core.ports.queries.membership_queries import MembershipQueries
from app.core.ports.repositories.member_repository import MemberRepository


class GetMemberUsecase:
    def __init__(self, member_repository: MemberRepository, membership_queries: MembershipQueries):
        self.member_repository = member_repository
        self.membership_queries = membership_queries

    def execute(self, member_id: UUID) -> DashboardMember:
        member = self.member_repository.find(member_id)
        # 포트가 None을 반환 = 미존재. 유스케이스가 도메인 에러코드로 승격한다.
        if member is None:
            raise AppException(MemberErrorCode.DASHBOARD_USER_NOT_FOUND)
        memberships = self.membership_queries.list_memberships(member_id) or []
        return dashboard_member_of(member, memberships)
