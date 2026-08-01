"""소속 부여 유스케이스.

목적: 관리자가 회원을 매장에 붙인다. 보관된 소속이 있으면 되살린다.
핵심 책임: 채널 어휘(`DashboardMembershipRole` 문자열)를 도메인 어휘(`StoreRole`)로 옮기고,
      원자 `grant` 를 부른 뒤 결과를 화면 계약으로 옮긴다.
주의: 중복 생성 방지·재활성 분기·선행 게이트(회원 active·미탈퇴, 매장 연결 가능)는 전부
      원자 `grant` 안에 있다 — 여기서 찾지 말 것. 쪼개면 판정과 실행 사이가 창이 된다.
주요 협력자: MembershipRepository(원자 `grant`), AdminQueries(소속 투영).
"""

from uuid import UUID

from app.common.clock import utc_now
from app.core.application.membership.membership_projection import membership_projection
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.ports.contracts.member import DashboardMembership, DashboardMembershipRole
from app.core.ports.queries.admin_queries import AdminQueries
from app.core.ports.repositories.membership_repository import MembershipRepository


class CreateMembershipUsecase:
    def __init__(
        self,
        membership_repository: MembershipRepository,
        admin_queries: AdminQueries,
        *,
        clock=utc_now,
    ):
        self.membership_repository = membership_repository
        self.admin_queries = admin_queries
        # 시각은 주입한다 — 저장소가 `utc_now()` 를 직접 읽던 자리를 걷었다(clock 규약 §3·§4).
        self.clock = clock

    def execute(
        self,
        *,
        member_id: UUID,
        store_id: UUID,
        store_role: DashboardMembershipRole,
    ) -> DashboardMembership:
        membership = self.membership_repository.grant(
            member_id=member_id,
            store_id=store_id,
            role=StoreRole(store_role),
            now=self.clock(),
        )
        return membership_projection(self.admin_queries, membership.id)
