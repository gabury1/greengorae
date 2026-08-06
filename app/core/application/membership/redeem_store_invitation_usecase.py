"""application · Usecase — 연결 키 한 장을 소비해 매장 소속을 만든다.

초대를 소진 표시하고 소속을 부여하는 일이 **한 트랜잭션**이고, 이 파일이 지는 것은 그 경계와
판정 순서다. 합류 뒤에 무엇을 하는지(세션 발급·감사 로그)는 여기 일이 아니다.

- 해시 변환 → 초대 조회 → 엔티티 판정 → 매장·회원 판정 → 소진 → 소속 부여 → 컨텍스트 조립.
- 판정은 짓지 않는다. 초대 한 행은 `StoreInvitation.ensure_usable`, 매장 상태는
  `StoreStatus.is_connectable`, 회원은 `Member.is_usable`, 소속 부여 규칙은
  `MembershipGrantService.grant` 가 진다. 매장 쪽은 조건을 묻고 이 경로의 코드를
  싣는 것이 전부라 여기서 두 줄로 편다 — 2026-08-06 전에는 그 두 줄이
  `member_service.ensure_invitation_store_active` 라는 이름으로 도메인에 있었는데,
  호출부가 여기 하나뿐이라 공유가 없었다.
- 트랜잭션은 **여기서 연다**(`UnitOfWork`). 그래서 소속 부여는 경계를 안 여는
  `MembershipGrantService.grant` 를 부른다.
- NOTE **경계는 쓰기 둘(소진 · 부여)까지만이다**(2026-08-06 좁힘). UoW 는 *"이 쓰기들은
  갈릴 수 없다"* 는 원자성 단위지 "요청 하나를 묶는 단위"가 아니다 — 조회·판정·조립을
  같이 감싸도 이 레포의 격리수준(READ COMMITTED, 설정 없음 = Postgres 기본)에서는
  스냅샷이 고정되지 않아 아무것도 더 지켜지지 않는다. 넓은 경계는 다음 사람에게
  "한 트랜잭션이니 읽기도 안전하다"는 거짓만 남긴다(UoW 규약 문서 §무엇을 감싸지 않는가).
- ⚠️ **그래서 게이트(4)와 쓰기(5) 사이에 창이 있다.** 경계를 좁혀서 생긴 위험이 아니라
  READ COMMITTED 에서 **원래 있던 것이 코드에 드러난 것**이다 — 넓은 `with` 는 그 창을
  덮은 적이 없고 가리기만 했다. 초대에 대한 진짜 방어는 `update` 의 잠긴 행 위
  재판정이다(5 참조). 매장·회원 게이트에는 그 방어가 없다(알고 두는 부채).
- NOTE **판정 순서가 곧 에러 코드 계약이다**: 초대(폐기 → 사용 → 만료) → 매장 → 회원.
  구 진단 헬퍼가 쓰던 순서를 그대로 지킨다. 바꾸면 같은 요청이 다른 코드를 받는다.
- NOTE **반환은 방금 만든 값으로 조립한다.** 커밋 뒤 재조회로 미루면 "어느 매장에 합류했나"가
  흔들린다 — 한 회원이 여러 매장에 동시에 활성일 수 있다(20260728_0001 이후 다점포·겸직).
- NOTE **`JoinStoreUsecase` 안에 인라인하지 않은 이유**는 하는 일이 달라서다. 그쪽은 세션
  발급이고 여기는 초대 한 장의 소비다. 합치면 이 트랜잭션을 재는 데 조인 토큰과 토큰
  서비스가 있어야 하는데, 실 DB 그물(`test_dashboard_invitation_api_db`)이 이 경로만
  직접 태운다.
- NOTE **2026-08-05 에 `application/auth/` 에서 여기로 옮겼다**(은수 지적: *"이거 invitation
  쪽 아니야? 멤버쉽쪽?"*). 초대 3종 중 발급·폐기는 이미 여기 있었고 소비만 혼자 auth 에
  있었다 — `JoinStoreUsecase`(auth)가 부른다는 것이 이유였는데, 그건 **누가 쓰는지**이지
  무엇인지가 아니다. 같은 날 걷어낸 `Auth*` 접두와 같은 결함이다.
- NOTE **아직 유스케이스가 유스케이스를 부른다** — `JoinStoreUsecase` 가 여기를 직접
  호출한다(`Usecase.md` §2 위반: *"공유할 조립은 헬퍼로 뺀다"*). 자리를 옮겼으니 다음은
  그 형태다 — 초대 소비 갈래의 조립 모듈로 접는 쪽이 후보다.
- NOTE 구 원자 `StoreInvitationRepository.redeem` 이 있던 자리다(2026-08-02 전환). 그 슬롯은
  세 테이블을 조인해 `WHERE` 절에 도메인 판정을 통째로 싣고 있었고, 그 탓에 같은 규칙이
  **세 벌**로 살았다(엔티티 · WHERE 절 · 진단 헬퍼). 그중 둘은 시계까지 갈려 있었다.
"""

from datetime import datetime
from uuid import UUID

from app.common.error import AppException, AuthErrorCode, MembershipErrorCode
from app.core.domain.models.member.store_invitation import InviteCode
from app.core.domain.services.membership.membership_grant_service import MembershipGrantService
from app.core.ports.contracts.session import (
    SessionContextView,
    SessionMemberView,
    SessionStoreView,
)
from app.core.ports.repositories.member_repository import MemberRepository
from app.core.ports.repositories.store_invitation_repository import StoreInvitationRepository
from app.core.ports.repositories.store_repository import StoreRepository
from app.core.ports.unit_of_work import UnitOfWork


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

    def execute(self, *, code: str, member_id: UUID, now: datetime) -> SessionContextView:
        """연결 키를 소비해 소속을 만든다. 같은 키로 두 소속이 생기지 않는다.

        1. 평문 키를 대조 형태(해시)로 옮긴다.
        2. 해시로 초대를 찾는다 — **술어로 거르지 않은** 행이 온다.
        3. 초대 한 행의 판정은 엔티티가 진다(폐기 → 사용 → 만료).
        4. 매장·회원을 엔티티로 읽어 상태 게이트를 태운다. 여기까지가 트랜잭션 **밖**이다.
        5. 경계를 연다 — 초대를 소진 표시한다. **되돌릴 수 없는 지점이다.**
        6. 소속을 부여한다(있으면 재활성). 5 와 갈리면 데이터가 깨지므로 같은 덩어리다.
        7. 경계 밖에서, 방금 읽고 만든 값으로 컨텍스트를 조립해 돌려준다.

        Args:
            code: 사람이 받아친 **평문** 연결 키. 대조 형태로 옮기는 것은 여기서 한다.
            member_id: 합류할 회원(조인 토큰이 확정한 값).
            now: 판정·기록 기준 시각. 호출자가 자기 시계를 넘긴다(clock 규약 §2·§3) —
                소진 시각과 소속 부여 시각이 같은 값이어야 한다.
        Returns:
            방금 합류한 매장으로 확정된 컨텍스트.
        Raises:
            AppException: 초대가 없거나 매장·회원 행이 없으면 INVITE_INVALID.
                폐기·사용·만료면 INVITE_REVOKED / …_ALREADY_USED / …_EXPIRED.
                매장이 연결 가능 상태가 아니면 STORE_NOT_ACTIVE, 회원이 쓸 수 없는
                상태면 MEMBER_NOT_ALLOWED.
        """
        # 1 원본 → 해시. 규칙(`strip().lower()` + HMAC)의 정본은 도메인 함수다.
        code_hash = InviteCode(value=code).hashed(secret=self._invite_code_hash_secret)

        # 2 해시로 찾는다. **술어로 거르지 않은** 행이 온다 — 폐기·사용·만료를
        #   구별해 다른 코드를 내려면 그 행이 필요하다(걸러 버리면 전부 "없는 초대").
        invitation = self._store_invitation_repository.find_by(code_hash=code_hash)
        if invitation is None:
            raise AppException(MembershipErrorCode.INVITE_INVALID)

        # 3 초대 한 행으로 판정되는 것은 엔티티가 진다.
        invitation.ensure_usable(now=now)

        # 4 매장·회원 상태는 초대 한 행 밖의 판정이라 초대 엔티티가 지지 않는다 —
        #   매장은 `StoreStatus.is_connectable`(조건의 정본), 회원은 `Member.is_usable`.
        #   행 자체가 없으면 "그런 초대는 못 쓴다" 로 접는다 — 구 판본도 조인이
        #   한쪽이라도 비면 INVITE_INVALID 였다(FK 가 있어 도달은 사실상 없다).
        #   NOTE 이 읽기는 저장값 그대로의 **엄격한 재구성**이라, 깨진 `schedule`
        #   JSONB 를 가진 매장에서는 번역 없는 500 이 난다 — 사장님이 합류 자체를
        #   못 한다. 여기는 **상태**가 필요해 `StoreQueries.exists` 로 피할 수 없다
        #   (`create_store_invitation_usecase` (1) 과 같은 자리다). 뿌리는
        #   `PostgresStoreRepository._store` 이고 복구 경로가 없다 — 08 문서 §D2.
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

        # 5·6 **경계는 쓰기 둘까지다.** 위 2~4 를 안에 넣어도 얻는 것이 없다 — 격리수준이
        #   READ COMMITTED 라 블록 안이라고 스냅샷이 고정되지 않고, 위 세 조회는 각자
        #   다른 시점을 본다(감싸든 안 감싸든 같다). 판정과 쓰기 사이의 창을 실제로 닫는
        #   것은 5 의 **잠긴 행 위 재판정**이다.
        with self._unit_of_work:
            # 5 소진 표시. **되돌릴 수 없는 지점이다.** 콜백 안의 `use` 가 **잠긴 행 위에서**
            #   `ensure_usable` 을 다시 걸므로, 3 과 여기 사이에 다른 소비가 끼어들면 그쪽이
            #   거절된다 — 같은 키로 두 소속이 생기지 않는다. 3 을 블록 안으로 옮겨도 이
            #   방어가 더 세지지 않는다(잠그는 것은 U 슬롯이지 `with` 가 아니다).
            self._store_invitation_repository.update(invitation.id, lambda entity: entity.use(now=now))

            # 6 소속 부여. **엔티티 팩토리도 재활성 분기도 그 도메인 서비스가 쥔다** —
            #   여기서 `Membership.grant` 를 직접 세우면 규칙이 두 벌로 갈린다.
            #   경계를 안 여는 서비스다: 이 블록이 그 경계다(중첩은 `RuntimeError`).
            #   ⚠️ `grant` 안의 `find_by` → `create`/`update` 는 이 덩어리 안이어야 한다.
            membership = self._membership_grant_service.grant(
                member_id=member_id,
                store_id=invitation.store_id,
                role=invitation.invite_role,
                now=now,
            )

        # 7 방금 읽은 매장·회원 + 방금 만든 소속으로 컨텍스트를 조립한다(위 NOTE).
        #   조립은 순수 계산이라 경계 밖이다 — 안에 두면 트랜잭션이 그만큼 길어질 뿐이다.
        return SessionContextView(
            member=SessionMemberView(
                id=member.id,
                email=member.email.value if member.email is not None else None,
                name=member.name,
                oauth_provider=member.oauth_provider,
                status=member.status,
                withdrawn_at=member.withdrawn_at,
            ),
            store=SessionStoreView(
                id=store.id,
                name=store.name,
                address=store.address,
                status=store.status,
            ),
            # 방금 부여한 엔티티를 그대로 싣는다 — 옮겨 담지 않는다.
            membership=membership,
        )
