"""application · Usecase — 매장 소유자를 초대하기 위한 1회용 연결 키를 발급한다.

사람이 전화로 받아치기 쉬운 평문 키를 만들어 대조 형태(해시)로 옮기고, 매장 상태 게이트를
태운 뒤 재발급(선행 폐기 + 새 행)을 한 덩어리로 돌린다. 평문 키가 프로세스 밖으로 나가는
곳은 이 반환 하나뿐이다 — 저장에는 해시만 남는다.

- 키 생성 → 시각 한 번 읽기 → 매장 존재·상태 판정 → 재발급 → 평문 키를 실은 결과 조립.
- 판정은 짓지 않는다: 연결 가능 조건은 `StoreStatus.is_connectable`, 해싱 규칙은
  `InviteCode.hashed`, "열린 것을 폐기하고 새로 낸다"는 `StoreInvitationIssueService.issue`.
- 트랜잭션은 여기서 연다(`UnitOfWork`) — 매장 판정부터 선행 폐기·INSERT 까지가 한 덩어리다.
- NOTE 소비 쪽(`RedeemStoreInvitationUsecase`)과 **같은 함수·같은 시크릿**을 써야 한다.
  한쪽만 고치면 발급한 키로 합류가 안 된다(예외도 로그도 없이 INVITE_INVALID 만 나온다).
- NOTE 쿨다운(30초)만 어댑터에 남아 있다 — 술어가 DB 시계끼리 비교해서다. 그래서 429 는 선행
  폐기 UPDATE 가 이미 발행된 뒤에 나오지만, 예외가 UoW 를 빠져나가며 롤백된다.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, MembershipErrorCode, StoreErrorCode
from app.core.domain.models.member.store_invitation import InviteCode, StoreInvitation
from app.core.domain.services.membership.store_invitation_issue_service import (
    StoreInvitationIssueService,
)
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.ports.repositories.store_repository import StoreRepository
from app.core.ports.unit_of_work import UnitOfWork


@dataclass(frozen=True)
class StoreInvitationIssuedResult:
    """발급된 연결 키 한 장 — 화면이 그대로 보여준다.

    NOTE `connection_key` 는 **평문 그대로 나가는 유일한 순간**이다. 저장은 해시로 하므로
    이 응답을 놓치면 같은 키를 다시 볼 수 없다(재발급만 가능).
    """

    store_id: UUID  # 이 키가 붙은 매장
    connection_key: str  # 점주에게 전달할 평문 키. 다시 조회할 수 없다
    invite_role: StoreRole  # 이 키로 합류하면 받는 역할
    expires_at: datetime  # 만료 시각(UTC). 지나면 소비되지 않는다


class CreateStoreInvitationUsecase:
    """평문 연결 키를 생성해 해시로 옮겨 저장하고, 평문 키를 한 번만 반환한다."""

    def __init__(
        self,
        invitation_issue_service: StoreInvitationIssueService,
        store_repository: StoreRepository,
        unit_of_work: UnitOfWork,
        *,
        invite_code_hash_secret: str,
        clock=utc_now,
    ):
        # 재발급이 옛 초대를 어떻게 다루는지는 **도메인 서비스가 정한다** — 여기는 순서만 짠다.
        self._invitation_issue_service = invitation_issue_service
        # 발급 대상 매장의 **상태**가 필요하다 — `StoreQueries.exists` 로는 답이 안 된다
        # (그쪽은 존재만 말한다). 그래서 R 슬롯으로 엔티티를 읽는다.
        self._store_repository = store_repository
        self._unit_of_work = unit_of_work
        # 시크릿은 도메인이 아니다 — 소유자는 `Settings.invite_code_hash_secret` 이고
        # 배선은 container 가 진다(`InviteCode.hashed` docstring).
        self._invite_code_hash_secret = invite_code_hash_secret
        self.clock = clock

    def execute(
        self,
        *,
        store_id: UUID,
        created_by_member_id: str | None,
    ) -> StoreInvitationIssuedResult:
        """평문 연결 키 한 장을 만들어 해시로 저장하고, 평문을 **한 번만** 돌려준다.

        1. 평문 키를 만든다. 이 값이 프로세스 밖으로 나가는 곳은 아래 반환 하나뿐이다
           (저장소엔 해시만 남는다). 발급 주체는 시스템·미인증 경로가 있어 `None` 을 허용하고,
           있으면 UUID 로 정규화한다.
        2. 시각을 한 번만 읽는다 — 폐기·발급·만료 산정이 같은 값을 써야 한다.
        3. 매장 존재·연결 가능을 도메인 판정에 맡긴다. **순서가 계약이다**: 존재 → 상태.
        4. 재발급 규칙(열린 초대 폐기 + 새 행)을 도메인 서비스가 한 덩어리로 돌린다.
        5. **저장된 행**의 만료 시각을 실어 결과를 세운다 — C 슬롯이 `RETURNING` 으로
           재구성해 준다.

        Args:
            store_id: 연결 키를 붙일 매장.
            created_by_member_id: 발급 주체. 시스템·미인증 경로가 있어 `None` 을 받는다.
        Returns:
            평문 키 한 장. 저장은 해시라 이 응답을 놓치면 같은 키를 다시 볼 수 없다.
        Raises:
            AppException: 매장이 없으면 `STORE_NOT_FOUND`, 연결 가능 상태가 아니면
                `STORE_NOT_CONNECTABLE`. 쿨다운(30초) 안이면 어댑터가
                `INVITE_RATE_LIMITED`(429)를 던지고, 그때까지 발행된 폐기 UPDATE 는
                UoW 를 빠져나가며 롤백된다.
        """

        # 1 평문이 프로세스 밖으로 나가는 곳은 아래 반환 하나뿐이다 — 저장은 해시다.
        connection_key = InviteCode.generate()
        created_by = UUID(created_by_member_id) if created_by_member_id else None

        # 2 시각은 한 번만 읽는다 — 폐기·발급·만료 산정이 같은 값을 써야 한다.
        now = self.clock()

        with self._unit_of_work:
            # 3 이 순서가 계약이다 — 존재(STORE_NOT_FOUND) → 상태(STORE_NOT_CONNECTABLE).
            store = self._store_repository.find(store_id)
            if store is None:
                raise AppException(StoreErrorCode.STORE_NOT_FOUND)
            if not store.status.is_connectable:
                raise AppException(MembershipErrorCode.STORE_NOT_CONNECTABLE)

            # 4 재발급 규칙(열린 초대 폐기 + 새 행)은 도메인 서비스가 한 덩어리로 돌린다.
            created = self._invitation_issue_service.issue(
                store_id=store_id,
                code_hash=connection_key.hashed(secret=self._invite_code_hash_secret),
                created_by_member_id=created_by,
                now=now,
            )

        # 5 만료 시각은 저장된 행에서 온다 — C 슬롯이 RETURNING 으로 재구성해 준다.
        return StoreInvitationIssuedResult(
            store_id=store_id,
            connection_key=connection_key.value,
            invite_role=StoreInvitation.ISSUABLE_ROLE,
            expires_at=created.expires_at,
        )
