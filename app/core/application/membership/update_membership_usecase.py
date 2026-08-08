"""application · Usecase — 관리자가 한 소속의 역할·상태를 고친다.

빈 본문을 저장소에 닿기 전에 거절하고, PATCH 본문을 엔티티 행위(`Membership.change`)로
옮겨 정본 U 슬롯에 넘긴 뒤, 결과를 화면 계약으로 조립한다. 역할과 상태를 둘 다 보내면
**한 트랜잭션**으로 간다.

- 마지막 owner 방어와 재활성 시 연결 가능성 검사는 U 의 **저장 시점 불변식**이 진다 —
  다른 소속 전체를 세야 아는 규칙이라 엔티티도 이 유스케이스도 못 진다.
- 주요 협력자: `MembershipRepository`(정본 U), `MembershipQueries`(소속 투영),
  `Membership`(전이).
"""

from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, MemberErrorCode, MembershipErrorCode
from app.common.partial_update import NOT_SENT
from app.core.application.membership.result.membership_result import MembershipResult
from app.core.domain.models.member.enums.membership_status import MembershipStatus
from app.core.domain.models.member.enums.store_role import StoreRole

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

    def execute(
        self,
        *,
        member_id: UUID,
        membership_id: UUID,
        store_role: StoreRole | str = NOT_SENT,
        status: MembershipStatus | str = NOT_SENT,
    ) -> MembershipResult:
        """한 소속의 역할·상태를 고친다. 둘을 함께 보내면 한 트랜잭션으로 간다.

        1. 빈 본문을 **대상 행을 잠그기 전에** 거절한다.
        2. PATCH 본문을 엔티티 행위(`mutate`)로 옮겨 정본 U 슬롯에 넘긴다.
        3. 커밋 뒤 투영을 읽어 결과로 옮긴다.

        Args:
            member_id: 인가 경계. 저장소가 락 술어에 함께 걸어, 남의 소속을 오조작하는
                요청이 프로세스 안까지 들어오지 않는다.
            membership_id: 고칠 소속.
            store_role: 안 보내면 `NOT_SENT` 가 남아 "안 바꿈"이 된다.
            status: 같음.
        Returns:
            매장 이름·상태를 조인한 소속 결과.
        Raises:
            AppException: 본문이 비었으면 `INVALID_MEMBER_PAYLOAD`. 그 (회원, 소속)
                짝이 없으면 `MEMBERSHIP_NOT_FOUND`, 이 변경이 매장에 활성 owner 를
                하나도 안 남기면 `LAST_OWNER_FORBIDDEN`, 되살리는 변경인데 회원·매장이
                연결 가능 상태가 아니면 `MEMBER_NOT_FOUND`·`STORE_NOT_FOUND`·
                `MEMBERSHIP_CONFLICT` — 뒤 셋은 U 의 저장 시점 불변식이 던진다.
        """
        # 빈 요청 거부 — 대상 행을 잠그기 **전에** 걸어야 한다. 순서를 옮기면 없는 소속에
        # 빈 본문을 보낼 때 400 이 404 로 바뀐다.
        sent = {
            key: value
            for key, value in (("store_role", store_role), ("status", status))
            if value is not NOT_SENT
        }
        if not sent:
            raise AppException(MemberErrorCode.INVALID_MEMBER_PAYLOAD)

        # 부재는 U 가 404 로 던진다.
        now = self.clock()
        membership = self.membership_repository.update(
            member_id=member_id,
            membership_id=membership_id,
            mutate=lambda membership: membership.change(now=now, **sent),
        )
        view = self.membership_queries.find_membership(membership.id)
        if view is None:
            raise AppException(MembershipErrorCode.MEMBERSHIP_NOT_FOUND)
        return MembershipResult.of(view)
