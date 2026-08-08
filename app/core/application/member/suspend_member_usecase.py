"""application · Usecase — 관리자가 회원의 접근을 막는다(관계는 유지, 문만 잠근다).

관리자가 회원의 접근을 막는다. 관계는 유지되고 문만 잠긴다 — 풀면 돌아온다. 정지를 엔티티
전이 한 줄로 옮기고, 결과를 Result 로 조립한다.

- 정본 U(`MemberRepository.update`)로 대상을 잠그고 엔티티 전이(`suspend`)를 먹인 뒤,
  `MembershipQueries` 로 소속 투영을 읽어 결과로 조립한다.
- 판정은 여기서 하지 않는다 — 전이는 Member 엔티티가, 마지막 owner 는 정본 U 의 저장 시점
  불변식이, 자기잠금은 라우트의 `forbid_self_target` 이 진다.
- 트랜잭션을 열지 않는다.
- NOTE 저장소에 `suspend` 전용 슬롯을 두지 않는다. 그 경로가 하는 일이 정본 U 와 **완전히
  같아졌다** — 같은 잠금, 같은 마지막 owner 방어(저장 시점 불변식), 같은 엔티티 호출, 같은
  저장. 둘을 남겨두면 상태 규칙이 바뀔 때 한쪽만 고치는 사고가 난다. 정지가 별도
  엔드포인트(DELETE)인 것은 채널 사정이고, 저장 계층까지 갈래를 만들 이유는 아니다.
- NOTE **그래서 `admin` 을 인자로 받지 않는다.** 본문에서 한 번도 안 읽히는데 시그니처에
  있으면 *이 유스케이스가 인가를 진다*는 거짓 신호가 된다. `UpdateMemberUsecase` 는 반대로
  받는데, 그쪽은 **본문의 값**으로 자기잠금을 판정해야 해서다(대상만 보는 선언적 가드로는 못
  막는다) — 그 비대칭이 뜻을 갖는다. 기록용으로 살릴 수도 없다: `members` 에 `suspended_by`
  같은 감사 컬럼이 없다.
"""

from uuid import UUID

from app.common.clock import utc_now
from app.core.application.member.result.member_detail_result import MemberDetailResult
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

    def execute(self, *, member_id: UUID) -> MemberDetailResult:
        """회원 한 명의 접근을 막는다.

        1. 정본 U 로 대상을 잠그고 엔티티 전이(`suspend`)를 먹인다. 대상 부재·전이 불가·
           마지막 owner 는 그 슬롯과 엔티티가 각각 거절한다.
        2. 소속 투영을 읽어 결과로 조립한다.

        Args:
            member_id: 정지할 회원.
        Returns:
            정지된 회원 + 소속 투영.
        Raises:
            AppException: 회원이 없으면 `MEMBER_NOT_FOUND`, 갈 수 없는 전이면
                `MEMBER_STATUS_TRANSITION_FORBIDDEN`, 어느 매장의 마지막 owner 면
                `LAST_OWNER_FORBIDDEN`.
        """
        now = self.clock()

        # 1 정본 U 로 대상을 잠그고 엔티티 전이(suspend)를 먹인다. 대상 부재는 U 슬롯이
        #   MEMBER_NOT_FOUND 로 던진다(정본 규약 `-> E`) — 별도 None 가드를 두지 않는다.
        member = self.member_repository.update(member_id, lambda entity: entity.suspend(now=now))

        # 2 소속 투영을 읽어 결과로 조립한다.
        memberships = self.membership_queries.list_memberships(member_id)
        return MemberDetailResult.of(member, memberships)
