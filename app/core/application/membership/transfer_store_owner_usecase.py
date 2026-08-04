"""매장 소유권 이전 유스케이스.

목적: 관리자가 그 매장의 owner 자리를 지정한 회원에게 준다.
핵심 책임: 조립(`membership_grants.promote_to_owner`)을 한 트랜잭션으로 돌리고, 결과를 이전
      결과 계약으로 조립한다.
주의: **기존 owner 를 강등하지 않는다.** 스키마가 매장당 다중 owner 를 허용하고, 응답의
      `previous_owner` 는 오늘 항상 `null` 이다(`ports/contracts/member.DashboardOwnerTransfer`
      주석). 그래서 조립에 `from_member_id` 인자가 없다 — 점유자 0인 파라미터를 미리 두면
      다음 사람이 그것을 채우려다 계약을 조용히 바꾼다.
⚠️ 투영 읽기는 UoW 블록 **밖**이다(`create_membership_usecase` 와 같은 이유).
주요 협력자: MembershipRepository(정본 C·R·U), UnitOfWork(트랜잭션 경계),
      membership_grants.promote_to_owner, MembershipQueries(소속 투영).
"""

from uuid import UUID

from app.common.clock import utc_now
from app.core.application.membership.membership_grants import promote_to_owner
from app.core.application.membership.membership_projection import membership_projection
from app.core.ports.contracts.member import DashboardOwnerTransfer
from app.core.ports.queries.membership_queries import MembershipQueries
from app.core.ports.repositories.membership_repository import MembershipRepository
from app.core.ports.unit_of_work import UnitOfWork


class TransferStoreOwnerUsecase:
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
        self.unit_of_work = unit_of_work
        self.clock = clock

    def execute(self, *, store_id: UUID, member_id: UUID) -> DashboardOwnerTransfer:
        owner = promote_to_owner(
            self.unit_of_work,
            self.membership_repository,
            member_id=member_id,
            store_id=store_id,
            now=self.clock(),
        )
        return DashboardOwnerTransfer(
            store_id=store_id,
            owner=membership_projection(self.membership_queries, owner.id),
            # 기존 owner 강등은 이 연산 범위 밖(스키마상 다중 owner 허용) → 표기하지 않는다.
            previous_owner=None,
        )
