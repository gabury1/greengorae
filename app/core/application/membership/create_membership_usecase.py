"""application · Usecase — 관리자가 회원을 매장에 붙인다. 보관된 소속이 있으면 되살린다.

핵심 책임: 트랜잭션 경계를 열어 부여(`MembershipGrantService.grant`)를 한 덩어리로 돌린 뒤,
      커밋된 결과를 화면 계약으로 옮긴다.
주의: 중복 생성 방지·재활성 분기·멱등 판정은 전부 `MembershipGrantService.grant` 안에 있다 —
      여기서 찾지 말 것. 저장소에는 `grant` 원자가 더 이상 없다(2026-08-02): 그 배치가
      `Membership.grant` 팩토리를 어댑터가 부르게 만들고 있었고, 묶여 있던 이유가 원자성이
      아니라 트랜잭션 경계라서 `UnitOfWork` 가 그것을 위로 올렸다.
NOTE 투영 읽기는 UoW 블록 **밖**이다 — 조회 포트가 자기 세션을 열므로 커밋 전에는 방금 쓴
      행이 안 보인다. 그래서 부여 블록이 먼저 닫히고 그 뒤에 `read_membership` 이 온다.
주요 협력자: MembershipGrantService(부여 규칙 — 정본 C·R·U 를 그 서비스가 쥔다),
      UnitOfWork(트랜잭션 경계), MembershipQueries(소속 투영).
"""

from uuid import UUID

from app.common.clock import utc_now
from app.core.application.membership.read_membership import read_membership
from app.core.application.membership.result.membership_result import MembershipResult
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.services.membership.membership_grant_service import MembershipGrantService

from app.core.ports.queries.membership_queries import MembershipQueries
from app.core.ports.unit_of_work import UnitOfWork


class CreateMembershipUsecase:
    def __init__(
        self,
        membership_grant_service: MembershipGrantService,
        membership_queries: MembershipQueries,
        *,
        unit_of_work: UnitOfWork,
        clock=utc_now,
    ):
        # 저장소를 직접 안 쥔다 — 이 유스케이스가 쓰는 슬롯은 전부 부여 규칙 안이다.
        self.membership_grant_service = membership_grant_service
        self.membership_queries = membership_queries
        # 트랜잭션 경계는 **여기서** 연다. `Service.md` §8 은 경계를 도메인 서비스로 보내지만
        # 판별식이 *"경계 안에서 잠근 것을 다시 재는가"* 이고, 이 자리의 경계 안은 사실상
        # 쓰기뿐이라(재판정은 `update` 슬롯 안의 `with_for_update` + 저장 시점 불변식이 진다)
        # 원자성이지 규칙이 아니다 — 그래서 위층이 열어도 된다. 초대 소비도 같은 결정으로
        # `RedeemStoreInvitationUsecase` 가 경계를 연다.
        # 저장소 슬롯 셋은 여기서 연 세션에 합류한다.
        self.unit_of_work = unit_of_work
        # 시각은 주입한다 — 저장소가 `utc_now()` 를 직접 읽던 자리를 걷었다(clock 규약 §3·§4).
        self.clock = clock

    def execute(
        self,
        *,
        member_id: UUID,
        store_id: UUID,
        store_role: StoreRole,
    ) -> MembershipResult:
        """회원을 매장에 붙인다. 보관된 소속이 있으면 되살리고, 활성이면 멱등이다.

        1. 트랜잭션을 열고 부여 규칙을 돌린다 — 신규·재활성·멱등의 갈래는 그 안에 있다.
        2. **커밋 뒤** 투영을 읽어 결과로 옮긴다(모듈 docstring 의 순서).

        Args:
            member_id: 붙일 회원.
            store_id: 붙일 매장.
            store_role: 부여할 역할. 이미 활성인데 역할이 다르면 거절이다 — 역할 변경은
                이 경로가 아니라 PATCH(`UpdateMembershipUsecase`)다.
        Returns:
            매장 이름·상태를 조인한 소속 결과.
        Raises:
            AppException: 이미 활성인데 요청 역할이 다르면
                `ACTIVE_MEMBERSHIP_ROLE_CONFLICT`. 회원·매장이 없거나 매장이 비운영이면
                쓰는 갈래에서 저장 시점 불변식이 던진다(`MembershipGrantService` 의
                "선행 게이트가 어디로 갔나").
        """
        with self.unit_of_work:
            membership = self.membership_grant_service.grant(
                member_id=member_id,
                store_id=store_id,
                role=StoreRole(store_role),
                now=self.clock(),
            )
        # 블록 **밖**이다 — 조회 포트가 자기 세션을 여니 커밋 전에 읽으면 방금 쓴 행이
        # 안 보인다. 이 줄을 위 블록 안으로 들이지 마라(모듈 docstring 의 NOTE).
        return read_membership(self.membership_queries, membership.id)
