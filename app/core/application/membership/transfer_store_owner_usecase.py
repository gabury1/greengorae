"""application · Usecase — 관리자가 그 매장의 owner 자리를 지정한 회원에게 준다.

핵심 책임: 트랜잭션 경계를 열어 승격(`MembershipGrantService.promote_to_owner`)을 한 덩어리로
      돌리고, 결과를 이전 결과 계약으로 조립한다.
주의: **기존 owner 를 강등하지 않는다.** 스키마가 매장당 다중 owner 를 허용하고, 응답의
      `previous_owner` 는 오늘 항상 `null` 이다(아래 `OwnerTransferResult`). 그래서 승격에 `from_member_id` 인자가 없다 — 점유자 0인 파라미터를 미리 두면
      다음 사람이 그것을 채우려다 계약을 조용히 바꾼다.
NOTE 투영 읽기는 UoW 블록 **밖**이다(`create_membership_usecase` 와 같은 이유).
주요 협력자: MembershipGrantService(승격 규칙 — 정본 C·R·U 를 그 서비스가 쥔다),
      UnitOfWork(트랜잭션 경계), MembershipQueries(소속 투영).
"""

from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.common.clock import utc_now
from app.core.application.membership.read_membership import read_membership
from app.core.application.membership.result.membership_result import MembershipResult
from app.core.domain.services.membership.membership_grant_service import MembershipGrantService

from app.core.ports.queries.membership_queries import MembershipQueries
from app.core.ports.unit_of_work import UnitOfWork


class OwnerTransferResult(BaseModel):
    """소유권 이전 한 건이 응용을 떠나는 모양.

    2026-08-04 전에는 `ports.contracts.member.DashboardOwnerTransfer` 였다 — 이 유스케이스가
    **조립하는데** 계약 층에 있었다. 결과는 그것을 만드는 유스케이스가 품는다.
    """

    # 응답 본문 그 자체다 — 라우터가 이 타입을 `response_model` 로 선언하고 통과시킨다.
    model_config = ConfigDict(frozen=True)

    store_id: UUID  # 소유권이 옮겨간 매장
    owner: MembershipResult  # 새 owner 의 소속 투영(매장 이름·상태 포함)
    # 기존 owner. **오늘은 항상 None 이다** — 강등이 이 연산 범위 밖이고(스키마상 다중 owner
    # 허용) 필드는 API 계약상 유지한다. 채우려면 강등을 먼저 정해야 한다.
    previous_owner: MembershipResult | None


class TransferStoreOwnerUsecase:
    def __init__(
        self,
        membership_grant_service: MembershipGrantService,
        membership_queries: MembershipQueries,
        *,
        unit_of_work: UnitOfWork,
        clock=utc_now,
    ):
        # 저장소를 직접 안 쥔다 — 이 유스케이스가 쓰는 슬롯은 전부 승격 규칙 안이다.
        self.membership_grant_service = membership_grant_service
        self.membership_queries = membership_queries
        # 경계는 **여기서** 연다 — `create_membership_usecase` 와 같은 이유다(`Service.md` §8
        # 판별식의 둘째 줄: 경계 안이 쓰기뿐이면 원자성일 뿐이라 위층이 열어도 된다).
        self.unit_of_work = unit_of_work
        self.clock = clock

    def execute(self, *, store_id: UUID, member_id: UUID) -> OwnerTransferResult:
        """그 매장의 owner 자리를 이 회원에게 준다. 소속이 없으면 만들고, 있으면 승격한다.

        1. 트랜잭션을 열고 승격 규칙을 돌린다 — 신규·재활성·역할 변경의 갈래는 그 안이다.
        2. 커밋 뒤 투영을 읽고, `previous_owner` 를 비운 채 결과로 세운다.

        Args:
            store_id: 소유권을 옮길 매장.
            member_id: 새 owner 가 될 회원.
        Returns:
            새 owner 의 소속 투영. `previous_owner` 는 **오늘 항상 `None`** 이다
                (기존 owner 를 강등하지 않는다 — 모듈 docstring).
        Raises:
            AppException: 회원·매장이 없거나 매장이 비운영이면 쓰는 갈래에서 저장 시점
                불변식이 던진다. 이미 owner·active 인 승격은 전이가 없어 그 게이트를
                안 지난다(`MembershipGrantService` 의 "선행 게이트가 어디로 갔나").
        """
        with self.unit_of_work:
            owner = self.membership_grant_service.promote_to_owner(
                member_id=member_id,
                store_id=store_id,
                now=self.clock(),
            )
        return OwnerTransferResult(
            store_id=store_id,
            # 블록 **밖**의 읽기다 — 커밋 전에 읽으면 방금 쓴 행이 안 보인다(모듈 NOTE).
            owner=read_membership(self.membership_queries, owner.id),
            # 기존 owner 강등은 이 연산 범위 밖(스키마상 다중 owner 허용) → 표기하지 않는다.
            previous_owner=None,
        )
