"""application · Usecase — 관리자가 그 매장의 owner 자리를 지정한 회원에게 준다.

XXX **정지된 회원을 owner 로 올릴 수 있고, 그 뒤 내릴 수 없어 매장이 잠긴다** — 백로그 Q.
      실 DB 로 재현했다(2026-08-06): 정지 회원이 **활성** 소속을 이미 갖고 있으면 승격이
      역할만 바꾸는데, U 슬롯의 저장 시점 불변식 ②는 *"비활성 → 활성"* 전이에만 걸려
      회원 상태를 아무도 안 본다. 그가 유일 owner 가 되면 이번엔 불변식 ①(마지막 owner
      방어)이 강등을 막는다.
      **고치기 전에 owner 규칙부터 정해야 한다** — 매장당 owner 가 몇이어야 하는지가
      어디에도 없다(DB 제약 0개, 코드는 "최소 1"과 다중 owner 를 함께 지키고, 프로덕션엔
      이미 활성 owner 가 0인 매장이 있다). 그 답이 이 게이트를 어느 쪽으로 넓힐지 정한다.

핵심 책임: 승격(`MembershipGrantService.promote_to_owner`)을 돌리고, 결과를 이전 결과
      계약으로 조립한다.
주의: **기존 owner 를 강등하지 않는다.** 스키마가 매장당 다중 owner 를 허용하고, 응답의
      `previous_owner` 는 오늘 항상 `null` 이다(아래 `OwnerTransferResult`). 그래서 승격에 `from_member_id` 인자가 없다 — 점유자 0인 파라미터를 미리 두면
      다음 사람이 그것을 채우려다 계약을 조용히 바꾼다.
NOTE **트랜잭션 경계가 없다**(2026-08-06 에 걷었다). 승격은 `find_by` 로 갈래를 고른 뒤
      `create` **또는** `update` 를 부르므로 **쓰기가 하나**다 — 갈릴 것이 없으니 묶을
      것도 없다(`UnitOfWork` 판별식: *"이 둘이 갈리면 데이터가 깨지나"*). 걷힌 블록이
      감추고 있던 것은 `find_by` 와 그 쓰기 사이의 창인데, 기본 격리수준
      (`READ COMMITTED`)에서 그 블록은 그 창을 막은 적이 없다. **드러난 창은 그대로 있고,
      닫는 것은 경계가 아니라 락이다**: `update` 갈래는 그 슬롯 안의 `with_for_update` 가
      닫고, `create` 갈래는 **아무 락도 안 닫아** 같은 쌍의 동시 삽입이 유니크 위반 →
      `MEMBERSHIP_CONFLICT`(409) 로 갈린다. `find_by(for_update=True)` 로는 그 창이 안
      닫힌다 — 잠글 행이 아직 없기 때문이다(`MembershipRepository.find_by` 의 실측).
      **알고 두는 부채다.** 닫으려면 부모 행(`members`)을 갈래 선택 **앞에서** 잠가야 하고,
      그건 이 판의 범위 밖이다.
주요 협력자: MembershipGrantService(승격 규칙 — 정본 C·R·U 를 그 서비스가 쥔다),
      MembershipQueries(소속 투영).
"""

from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.common.clock import utc_now
from app.common.error import AppException, MembershipErrorCode
from app.core.application.membership.result.membership_result import MembershipResult
from app.core.domain.services.membership.membership_grant_service import MembershipGrantService

from app.core.ports.queries.membership_queries import MembershipQueries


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
        clock=utc_now,
    ):
        # 저장소를 직접 안 쥔다 — 이 유스케이스가 쓰는 슬롯은 전부 승격 규칙 안이다.
        self.membership_grant_service = membership_grant_service
        self.membership_queries = membership_queries
        # `UnitOfWork` 를 안 받는다 — 묶을 쓰기가 하나뿐이다(모듈 NOTE).
        self.clock = clock

    def execute(self, *, store_id: UUID, member_id: UUID) -> OwnerTransferResult:
        """그 매장의 owner 자리를 이 회원에게 준다. 소속이 없으면 만들고, 있으면 승격한다.

        1. 승격 규칙을 돌린다 — 신규·재활성·역할 변경의 갈래는 그 안이다.
        2. 투영을 읽고, `previous_owner` 를 비운 채 결과로 세운다.

        Args:
            store_id: 소유권을 옮길 매장.
            member_id: 새 owner 가 될 회원.
        Returns:
            새 owner 의 소속 투영. `previous_owner` 는 **오늘 항상 `None`** 이다
                (기존 owner 를 강등하지 않는다 — 모듈 docstring).
        Raises:
            AppException: 회원·매장이 없거나 매장이 비운영이면 쓰는 갈래에서 저장 시점
                불변식이 던진다. 이미 owner·active 인 승격은 전이가 없어 그 게이트를
                안 지난다(`MembershipGrantService` 의 "선행 게이트는 쓰는 갈래에만" 항).
        """
        owner = self.membership_grant_service.promote_to_owner(
            member_id=member_id,
            store_id=store_id,
            now=self.clock(),
        )
        view = self.membership_queries.find_membership(owner.id)
        if view is None:
            raise AppException(MembershipErrorCode.MEMBERSHIP_NOT_FOUND)

        return OwnerTransferResult(
            store_id=store_id,
            # 쓰기 슬롯이 자기 트랜잭션으로 이미 커밋한 뒤의 읽기다 — 조회 포트는 자기
            # 세션을 열어 합류하지 않으므로 순서가 뒤집히면 방금 쓴 행이 안 보인다.
            owner=MembershipResult.of(view),
            # 기존 owner 강등은 이 연산 범위 밖(스키마상 다중 owner 허용) → 표기하지 않는다.
            previous_owner=None,
        )
