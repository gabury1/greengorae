"""소속 수정 유스케이스.

목적: 관리자가 한 소속의 역할·상태를 고친다. 둘을 함께 보내면 **한 트랜잭션**으로 간다.
핵심 책임: 빈 본문을 저장소에 닿기 전에 거절하고, PATCH 본문을 엔티티 행위(`mutate`)로
      옮겨 정본 U 슬롯에 넘긴 뒤, 결과를 화면 계약으로 조립한다.
주의: 마지막 owner 방어와 재활성 시 연결 가능성 검사는 U 의 **저장 시점 불변식**이 진다 —
      다른 소속 전체를 세야 아는 규칙이라 엔티티도 이 유스케이스도 못 진다.
주요 협력자: MembershipRepository(정본 U), MembershipQueries(소속 투영),
      membership_mutations.membership_mutation.
"""

from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, MemberErrorCode
from app.core.application.membership.membership_mutations import membership_mutation
from app.core.application.membership.membership_projection import membership_projection
from app.core.ports.contracts.member import DashboardMembership
from app.core.ports.queries.membership_queries import MembershipQueries
from app.core.ports.repositories.membership_repository import MembershipRepository


class UpdateMembershipUsecase:
    def __init__(
        self,
        membership_repository: MembershipRepository,
        membership_queries: MembershipQueries,
        *,
        clock=utc_now,
    ):
        self.membership_repository = membership_repository
        self.membership_queries = membership_queries
        self.clock = clock

    def execute(self, *, member_id: UUID, membership_id: UUID, fields: dict) -> DashboardMembership:
        # 빈 요청 거부 — 구 어댑터가 대상 행을 잠그기 **전에** 하던 검사다. 순서를 옮기면
        # 없는 소속에 빈 본문을 보낼 때 400 이 404 로 바뀐다.
        if not fields:
            raise AppException(MemberErrorCode.DASHBOARD_INVALID_USER_PAYLOAD)

        # `member_id` 는 인가 경계다 — 저장소가 락 술어에 함께 걸어, 남의 소속을 오조작하는
        # 요청이 프로세스 안까지 들어오지 않는다. 부재는 U 가 404 로 던진다(구 계약의
        # `None` 반환이 정본 규약 `-> E` 로 바뀌면서 이 자리의 가드가 사라졌다).
        membership = self.membership_repository.update(
            member_id=member_id,
            membership_id=membership_id,
            mutate=membership_mutation(fields, now=self.clock()),
        )
        return membership_projection(self.membership_queries, membership.id)
