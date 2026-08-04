"""회원 목록 조회 유스케이스.

목적: 대시보드 회원 목록을 조건(검색어·상태·매장)으로 좁혀 한 페이지 돌려준다.
핵심 책임: 입력을 저장소 포트 호출로 옮기는 것뿐 — 판정도 변환도 하지 않는다.
주의: 목록은 조회 투영으로 바로 간다(Entity 부품 §3 — 목록·집계는 엔티티를 거치지 않는다).
      건마다 엔티티를 세우면 얻는 것 없이 비용만 늘고, 이 길에서는 아무것도 쓰지 않는다.
주요 협력자: MemberQueries(조회 위임 대상 — 조인·집계가 실린 목록 투영이라 정본 포트가 아니다).
"""

from uuid import UUID

from app.core.ports.contracts.member import DashboardMemberStatus
from app.core.ports.queries.member_queries import MemberQueries


class ListMembersUsecase:
    def __init__(self, member_queries: MemberQueries):
        self.member_queries = member_queries

    def execute(
        self,
        *,
        query: str | None = None,
        status: DashboardMemberStatus | None = None,
        store_id: UUID | None = None,
        limit: int = 50,
    ):
        return self.member_queries.list_members(
            query=query,
            status=status,
            store_id=store_id,
            limit=limit,
        )
