"""소속 보관 유스케이스.

목적: 관리자가 회원을 매장에서 뗀다. 물리 삭제가 아니라 상태 전이라 되돌릴 수 있다.
핵심 책임: 보관을 엔티티 전이 한 줄로 옮기고, 결과를 화면 계약으로 조립한다.
주의: 저장소에 `archive` 전용 슬롯을 두지 않는다. 그 경로가 하는 일이 정본 U 와 **같다** —
      같은 잠금(`membership_id` + `member_id`), 같은 마지막 owner 방어(저장 시점 불변식),
      같은 엔티티 호출, 같은 저장. 구 어댑터도 `archive_membership` 을
      `update_membership(fields={"status": "archived"})` 로 위임하고 있었다.

      보관이 별도 엔드포인트(DELETE)인 것은 채널 사정이고, 저장 계층까지 갈래를 만들 이유는
      아니다. 같은 이유로 본문 매핑도 `membership_mutation` 을 공유한다 — 이미 보관된 소속에
      다시 보내도 200 인 멱등 계약이 두 경로에서 갈리지 않는다.
주요 협력자: MembershipRepository(정본 U), MembershipQueries(소속 투영).
"""

from uuid import UUID

from app.common.clock import utc_now
from app.core.application.membership.membership_mutations import membership_mutation
from app.core.application.membership.read_membership import read_membership
from app.core.application.membership.result.membership_result import MembershipResult
from app.core.domain.models.member.enums.membership_status import MembershipStatus

from app.core.ports.queries.membership_queries import MembershipQueries
from app.core.ports.repositories.membership_repository import MembershipRepository


class ArchiveMembershipUsecase:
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

    def execute(self, *, member_id: UUID, membership_id: UUID) -> MembershipResult:
        membership = self.membership_repository.update(
            member_id=member_id,
            membership_id=membership_id,
            mutate=membership_mutation({"status": MembershipStatus.ARCHIVED.value}, now=self.clock()),
        )
        return read_membership(self.membership_queries, membership.id)
