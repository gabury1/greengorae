"""application · Usecase — 연결 키 한 장을 소비해 매장 소속을 만든다.

평문 키를 대조 형태로 옮겨 초대를 찾고, 초대·매장·회원 게이트를 차례로 태운 뒤 소진과 소속
부여를 한 덩어리로 묶는다. 합류 뒤에 무엇을 하는지(세션 발급·감사 로그)는 여기 일이 아니다.

- 해시 변환 → 초대 조회 → 초대 판정 → 매장·회원 판정 → 소진 → 소속 부여 → 결과 조립.
- 판정은 짓지 않는다: `InviteCode.hashed` · `StoreInvitation.ensure_usable` ·
  `StoreStatus.is_connectable` · `Member.is_usable` · `MembershipGrantService.grant`.
- 트랜잭션은 여기서 열고 **쓰기 둘(소진 · 부여)까지만** 감싼다 — 격리수준이 READ COMMITTED 라
  조회·판정을 같이 감싸도 더 지켜지는 것이 없다. 그래서 부여는 경계를 안 여는 도메인 서비스다.
- NOTE **판정 순서가 곧 에러 코드 계약이다**: 초대(폐기 → 사용 → 만료) → 매장 → 회원.
  바꾸면 같은 요청이 다른 코드를 받는다.
- NOTE 게이트와 쓰기 사이에 창이 있다. 초대는 `update` 콜백의 `use` 가 **잠긴 행 위에서**
  다시 판정해 막히지만, 매장·회원 게이트에는 그 방어가 없다(알고 두는 부채).
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.common.error import AppException, AuthErrorCode, MembershipErrorCode
from app.core.domain.models.member.member import MemberStatus, OauthProvider
from app.core.domain.models.member.membership import Membership
from app.core.domain.models.member.store_invitation import InviteCode
from app.core.domain.models.store.enums.store_status import StoreStatus
from app.core.domain.services.membership.membership_grant_service import MembershipGrantService
from app.core.ports.repositories.member_repository import MemberRepository
from app.core.ports.repositories.store_invitation_repository import StoreInvitationRepository
from app.core.ports.repositories.store_repository import StoreRepository
from app.core.ports.unit_of_work import UnitOfWork


@dataclass(frozen=True)
class StoreInvitationRedeemedResult:
    """연결 키 한 장을 소비한 결과 — **누가 · 어느 매장에 · 어떤 소속으로** 합류했는가.

    `RedeemStoreInvitationUsecase.execute` 의 반환이다. 값은 전부 **그 트랜잭션이 방금 읽고
    만든 것**이고 재조회가 없다 — 한 회원이 여러 매장에 동시에 활성일 수 있어, `member_id` 로
    다시 고르면 방금 합류한 매장이 아닐 수 있다(20260728_0001 이후 다점포·겸직).

    NOTE **2026-08-06 전에는 이 자리가 `SessionContextView`(포트 계약)였다.** 유스케이스가
    저장소 경계의 View 를 손으로 조립하고 있었다 — View 는 저장소가 만들어 응용에 건네는
    모양이고, 응용이 내는 모양은 응용이 소유한다(`MembershipResult.of` 가 같은 선이다,
    은수 결정 2026-08-04). 지금은 세션 컨텍스트로 옮겨 담는 일을 세션 갈래의 주인인
    `JoinStoreUsecase` 가 진다.

    NOTE **`membership` 만 도메인 엔티티다** — Result 부품이 금하는 *"Entity 통째로"* 에서 벗어난다.
    이것은 채널로 나가는 응답 본문이 아니라 유스케이스 하나(`JoinStoreUsecase`)가 받는
    결과이고, 그쪽이 세우는 `SessionContextView.membership` 이 **엔티티를 요구한다**
    (2026-08-05 에 읽기 모델 `AuthMembership` 을 걷고 엔티티로 통일한 자리다). 스칼라로
    풀면 응용층이 도메인 엔티티를 다시 지어야 한다 — 그게 더 나쁘다.
    """

    member_id: UUID  # 합류한 회원 uuid7
    member_email: str | None  # 표시용. provider 가 안 주면 None(카카오가 그렇다)
    member_name: str | None  # 표시 이름
    member_oauth_provider: OauthProvider  # 로그인 수단
    member_status: MemberStatus  # 게이트를 통과한 상태 — 세 값 전부 올 수 있다
    member_withdrawn_at: datetime | None  # 탈퇴 시각. 안 했으면 None
    store_id: UUID  # 합류한 매장 uuid7
    store_name: str  # 표시 이름
    store_address: str  # 표시 주소
    store_status: StoreStatus  # 연결 가능 판정을 통과한 상태(ACTIVE 또는 ONBOARDING)
    membership: Membership  # 방금 부여(또는 재활성)된 소속. 도메인 서비스가 만든 그대로다


class RedeemStoreInvitationUsecase:
    def __init__(
        self,
        store_invitation_repository: StoreInvitationRepository,
        store_repository: StoreRepository,
        member_repository: MemberRepository,
        membership_grant_service: MembershipGrantService,
        unit_of_work: UnitOfWork,
        *,
        invite_code_hash_secret: str,
    ):
        self._store_invitation_repository = store_invitation_repository
        self._store_repository = store_repository
        self._member_repository = member_repository
        self._membership_grant_service = membership_grant_service
        self._unit_of_work = unit_of_work
        # 발급 쪽(`CreateStoreInvitationUsecase`)과 **같은 값**이어야 한다 — 갈리면 발급한
        # 키로 합류가 안 되고, 예외도 로그도 없이 INVITE_INVALID 만 나온다.
        self._invite_code_hash_secret = invite_code_hash_secret

    def execute(self, *, code: str, member_id: UUID, now: datetime) -> StoreInvitationRedeemedResult:
        """연결 키를 소비해 소속을 만든다. 같은 키로 두 소속이 생기지 않는다.

        1. 평문 키를 대조 형태(해시)로 옮긴다.
        2. 해시로 초대를 찾는다 — **술어로 거르지 않은** 행이 온다. 폐기·사용·만료를 구별해
           다른 코드를 내려면 그 행이 필요하다(걸러 버리면 전부 "없는 초대"가 된다).
        3. 초대 한 행의 판정은 엔티티가 진다(폐기 → 사용 → 만료).
        4. 매장·회원을 엔티티로 읽어 상태 게이트를 태운다. 여기까지가 트랜잭션 **밖**이다.
        5. 경계를 연다 — 초대를 소진 표시한다. **되돌릴 수 없는 지점이다.**
        6. 소속을 부여한다(있으면 재활성). 5 와 갈리면 데이터가 깨지므로 같은 덩어리다.
        7. 경계 밖에서, 방금 읽고 만든 값으로 결과를 조립해 돌려준다.

        Args:
            code: 사람이 받아친 **평문** 연결 키. 대조 형태로 옮기는 것은 여기서 한다.
            member_id: 합류할 회원(조인 토큰이 확정한 값).
            now: 판정·기록 기준 시각. 호출자가 자기 시계를 넘긴다(clock 규약 §2·§3) —
                소진 시각과 소속 부여 시각이 같은 값이어야 한다.
        Returns:
            방금 합류한 매장으로 확정된 결과(`StoreInvitationRedeemedResult`).
        Raises:
            AppException: 초대가 없거나 매장·회원 행이 없으면 INVITE_INVALID.
                폐기·사용·만료면 INVITE_REVOKED / …_ALREADY_USED / …_EXPIRED.
                매장이 연결 가능 상태가 아니면 STORE_NOT_ACTIVE, 회원이 쓸 수 없는
                상태면 MEMBER_NOT_ALLOWED.
        """

        # 1 원본 → 대조 형태. 해싱 규칙의 정본은 도메인 값객체다.
        code_hash = InviteCode(value=code).hashed(secret=self._invite_code_hash_secret)

        # 2 술어로 거르지 않은 행이 온다 — 폐기·사용·만료를 구별해야 코드가 갈린다.
        invitation = self._store_invitation_repository.find_by(code_hash=code_hash)
        if invitation is None:
            raise AppException(MembershipErrorCode.INVITE_INVALID)

        # 3 한 행의 판정은 엔티티가 진다 — 폐기 → 사용 → 만료.
        invitation.ensure_usable(now=now)

        # 4 이 순서가 에러 코드 계약이다 — 초대 → 매장 → 회원.
        store = self._store_repository.find(invitation.store_id)
        if store is None:
            raise AppException(MembershipErrorCode.INVITE_INVALID)
        if not store.status.is_connectable:
            raise AppException(AuthErrorCode.STORE_NOT_ACTIVE)
        member = self._member_repository.find(member_id)
        if member is None:
            raise AppException(MembershipErrorCode.INVITE_INVALID)
        if not member.is_usable():
            raise AppException(AuthErrorCode.MEMBER_NOT_ALLOWED)

        # 5 되돌릴 수 없는 지점이다 — 콜백의 `use` 가 잠긴 행 위에서 다시 판정한다.
        with self._unit_of_work:
            self._store_invitation_repository.update(invitation.id, lambda entity: entity.use(now=now))

            # 6 부여는 경계를 안 여는 도메인 서비스다 — 5 와 갈리면 데이터가 깨진다.
            membership = self._membership_grant_service.grant(
                member_id=member_id,
                store_id=invitation.store_id,
                role=invitation.invite_role,
                now=now,
            )

        # 7 경계 밖에서, 방금 읽고 만든 값으로만 조립한다 — 재조회가 없다.
        return StoreInvitationRedeemedResult(
            member_id=member.id,
            member_email=member.email.value if member.email is not None else None,
            member_name=member.name,
            member_oauth_provider=member.oauth_provider,
            member_status=member.status,
            member_withdrawn_at=member.withdrawn_at,
            store_id=store.id,
            store_name=store.name,
            store_address=store.address,
            store_status=store.status,
            membership=membership,
        )
