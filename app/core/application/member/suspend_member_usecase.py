"""회원 정지 유스케이스.

목적: 관리자가 회원의 접근을 막는다. 관계는 유지되고 문만 잠긴다 — 풀면 돌아온다.
핵심 책임: 정지를 엔티티 전이 한 줄로 옮기고, 결과를 Result 로 조립한다.

주의: 저장소에 `suspend` 전용 슬롯을 두지 않는다. 그 경로가 하는 일이 정본 U 와 **완전히
      같아졌다** — 같은 잠금, 같은 마지막 owner 방어(저장 시점 불변식), 같은 엔티티 호출,
      같은 저장. 둘을 남겨두면 상태 규칙이 바뀔 때 한쪽만 고치는 사고가 난다(오늘 걷어낸
      11겹이 그렇게 번졌다).

      정지가 별도 엔드포인트(DELETE)인 것은 채널 사정이고, 저장 계층까지 갈래를 만들 이유는
      아니다. 판정도 여기서 하지 않는다 — 전이는 Member 엔티티가, 마지막 owner 는 정본 U 의
      저장 시점 불변식이, 자기잠금은 라우트의 `forbid_self_target` 이 진다.
주요 협력자: MemberRepository(정본 U), MembershipQueries(소속 투영).
"""

from uuid import UUID

from app.common.clock import utc_now
from app.core.application.member.result.member_detail_result import MemberDetailResult
from app.core.ports.external.dashboard_auth import DashboardSession
from app.core.ports.queries.membership_queries import MembershipQueries
from app.core.ports.repositories.member_repository import MemberRepository


class SuspendMemberUsecase:
    def __init__(
        self,
        member_repository: MemberRepository,
        membership_queries: MembershipQueries,
        *,
        clock=utc_now,
    ):
        self.member_repository = member_repository
        self.membership_queries = membership_queries
        self.clock = clock

    def execute(self, member_id: UUID, admin: DashboardSession) -> MemberDetailResult:
        now = self.clock()
        # 대상 부재는 U 슬롯이 MEMBER_NOT_FOUND 로 던진다 — 구 계약의 `None` 반환이
        # 정본 규약(`-> E`, 부재는 도메인 예외)으로 바뀌면서 이 자리의 가드가 사라졌다.
        member = self.member_repository.update(member_id, lambda entity: entity.suspend(now=now))
        memberships = self.membership_queries.list_memberships(member_id) or []
        return MemberDetailResult.of(member, memberships)
