"""소속 부여 유스케이스.

목적: 관리자가 회원을 매장에 붙인다. 보관된 소속이 있으면 되살린다.
핵심 책임: 채널 어휘(`DashboardMembershipRole` 문자열)를 도메인 어휘(`StoreRole`)로 옮기고,
      조립(`membership_grants.grant`)을 한 트랜잭션으로 돌린 뒤 결과를 화면 계약으로 옮긴다.
주의: 중복 생성 방지·재활성 분기·멱등 판정은 전부 `membership_grants.grant` 안에 있다 —
      여기서 찾지 말 것. 저장소에는 `grant` 원자가 더 이상 없다(2026-08-02): 그 배치가
      `Membership.grant` 팩토리를 어댑터가 부르게 만들고 있었고, 묶여 있던 이유가 원자성이
      아니라 트랜잭션 경계라서 `UnitOfWork` 가 그것을 위로 올렸다.
⚠️ 투영 읽기는 UoW 블록 **밖**이다 — 조회 포트가 자기 세션을 열므로 커밋 전에는 방금 쓴
      행이 안 보인다. 그래서 조립이 먼저 끝나고 그 뒤에 `membership_projection` 이 온다.
주요 협력자: MembershipRepository(정본 C·R·U), UnitOfWork(트랜잭션 경계),
      membership_grants.grant, MembershipQueries(소속 투영).
"""

from uuid import UUID

from app.common.clock import utc_now
from app.core.application.membership.membership_grants import grant as grant_membership
from app.core.application.membership.membership_projection import membership_projection
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.ports.contracts.member import DashboardMembership, DashboardMembershipRole
from app.core.ports.queries.membership_queries import MembershipQueries
from app.core.ports.repositories.membership_repository import MembershipRepository
from app.core.ports.unit_of_work import UnitOfWork


class CreateMembershipUsecase:
    def __init__(
        self,
        membership_repository: MembershipRepository,
        membership_queries: MembershipQueries,
        *,
        unit_of_work: UnitOfWork,
        clock=utc_now,
    ):
        self.membership_repository = membership_repository
        self.membership_queries = membership_queries
        # 트랜잭션 경계는 조립이 연다 — 저장소 슬롯 셋이 그 세션에 합류한다.
        self.unit_of_work = unit_of_work
        # 시각은 주입한다 — 저장소가 `utc_now()` 를 직접 읽던 자리를 걷었다(clock 규약 §3·§4).
        self.clock = clock

    def execute(
        self,
        *,
        member_id: UUID,
        store_id: UUID,
        store_role: DashboardMembershipRole,
    ) -> DashboardMembership:
        membership = grant_membership(
            self.unit_of_work,
            self.membership_repository,
            member_id=member_id,
            store_id=store_id,
            role=StoreRole(store_role),
            now=self.clock(),
        )
        return membership_projection(self.membership_queries, membership.id)
