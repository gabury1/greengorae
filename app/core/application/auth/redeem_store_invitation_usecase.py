"""매장 연결 키 **소비**(초대코드 → 소속) 유스케이스.

목적: 평문 연결 키와 회원 식별자를 받아, 그 초대를 소진 표시하고 소속을 부여한 뒤
      **어느 매장에 합류했는지 확정된** 컨텍스트를 돌려준다.

**조율이 왜 여기로 왔나**(2026-08-02). 구 원자 `StoreInvitationRepository.redeem` 은 초대·매장·
회원 세 테이블을 한 SELECT 로 조인하고 그 `WHERE` 절에 도메인 판정을 통째로 싣고 있었다
(`revoked_at is null`·`used_at is null`·`expires_at > now()`·`status in (...)`·`usable_member`).
그래서 같은 규칙이 **세 벌**로 살았다 — 엔티티(`StoreInvitation.ensure_usable`) · 그 WHERE 절 ·
실패 진단 헬퍼(`_raise_invitation_error`). 게다가 그중 둘은 시계까지 갈려 있었다(WHERE 는
`func.now()`, 진단은 `datetime.now`). 묶여 있던 진짜 이유는 원자성이 아니라 **트랜잭션 경계가
어댑터에만 있어서**였고, `UnitOfWork` 가 그것을 진다.

**왜 `JoinStoreUsecase` 안에 인라인하지 않았나.** 그쪽 일은 세션 발급(토큰 검증 → 소속 확보 →
토큰 서명 → 감사 로그)이고, 여기 일은 **초대 한 장의 소비 트랜잭션**이다. 둘을 한 클래스에
두면 이 트랜잭션을 재려면 조인 토큰과 토큰 서비스가 있어야 한다 — 실제로 실 DB 그물
(`tests/integration/test_dashboard_invitation_api_db.py`)이 이 경로만 직접 태운다.

⚠️ **반환은 방금 만든 값으로 조립한다.** 커밋 뒤 재조회로 미루면 "어느 매장에 합류했나"가
흔들린다 — 한 회원이 여러 매장에 동시에 활성일 수 있다(20260728_0001 이후 다점포 점주·겸직).

⚠️ **판정 순서가 곧 에러 코드 계약이다**: 초대(폐기 → 사용 → 만료) → 매장 상태 → 회원 상태.
구 진단 헬퍼가 쓰던 순서를 그대로 지킨다. 순서를 바꾸면 같은 요청이 다른 코드를 받는다.

주요 협력자:
  - ports.unit_of_work.UnitOfWork (소진 표시 + 소속 부여의 트랜잭션 경계)
  - ports.repositories.store_invitation_repository.StoreInvitationRepository (find_by·update)
  - ports.repositories.store_repository.StoreRepository / member_repository.MemberRepository
    (매장·회원을 엔티티로 읽어 상태 판정에 넘긴다)
  - application.membership.membership_grants.grant_in_transaction (소속 부여·재활성 조립)
    — 저장소 원자 `MembershipRepository.grant` 가 같은 판에 걷혔다. 그 조립은 `find_by` →
    `create`/`update` 세 슬롯이라 트랜잭션이 필요한데, 여기는 이미 열려 있으므로
    경계를 안 여는 쪽(`_in_transaction`)을 부른다 — `grant` 를 부르면 중첩 거절이다.
  - domain.services.member_service (매장·회원 상태 판정)
  - domain.services.member.invite_code.hash_invite_code (원본 키 → 대조 형태)
"""

from datetime import datetime
from uuid import UUID

from app.common.error import AppException, AuthErrorCode
from app.core.application.membership.membership_grants import grant_in_transaction
from app.core.ports.contracts.session import (
    SessionMemberView,
    SessionContextView,
    SessionStoreView,
)
from app.core.domain.services.member.invite_code import hash_invite_code
from app.core.domain.services.member_service import (
    ensure_invitation_member_allowed,
    ensure_invitation_store_active,
)
from app.core.ports.repositories.member_repository import MemberRepository
from app.core.ports.repositories.membership_repository import MembershipRepository
from app.core.ports.repositories.store_invitation_repository import StoreInvitationRepository
from app.core.ports.repositories.store_repository import StoreRepository
from app.core.ports.unit_of_work import UnitOfWork


class RedeemStoreInvitationUsecase:
    def __init__(
        self,
        store_invitation_repository: StoreInvitationRepository,
        store_repository: StoreRepository,
        member_repository: MemberRepository,
        membership_repository: MembershipRepository,
        unit_of_work: UnitOfWork,
        *,
        invite_code_hash_secret: str,
    ):
        self._store_invitation_repository = store_invitation_repository
        self._store_repository = store_repository
        self._member_repository = member_repository
        self._membership_repository = membership_repository
        self._unit_of_work = unit_of_work
        # 발급 쪽(`CreateStoreInvitationUsecase`)과 **같은 값**이어야 한다 — 갈리면 발급한
        # 키로 합류가 안 되고, 예외도 로그도 없이 AUTH_INVITE_INVALID 만 나온다.
        self._invite_code_hash_secret = invite_code_hash_secret

    def execute(self, *, code: str, member_id: UUID, now: datetime) -> SessionContextView:
        """연결 키를 소비해 소속을 만든다.

        Args:
            code: 사람이 받아친 **평문** 연결 키. 대조 형태로 옮기는 것은 여기서 한다.
            member_id: 합류할 회원(조인 토큰이 확정한 값).
            now: 판정·기록 기준 시각. 호출자가 자기 시계를 넘긴다(clock 규약 §2·§3) —
                소진 시각과 소속 부여 시각이 같은 값이어야 한다.
        Returns:
            방금 합류한 매장으로 확정된 컨텍스트.
        Raises:
            AppException: 초대가 없거나 매장·회원 행이 없으면 AUTH_INVITE_INVALID.
                폐기·사용·만료면 AUTH_INVITE_REVOKED / …_ALREADY_USED / …_EXPIRED.
                매장이 연결 가능 상태가 아니면 AUTH_STORE_NOT_ACTIVE, 회원이 쓸 수 없는
                상태면 AUTH_MEMBER_NOT_ALLOWED.
        """
        # 원본 → 해시. 규칙(`strip().lower()` + HMAC)의 정본은 도메인 함수다.
        code_hash = hash_invite_code(code, secret=self._invite_code_hash_secret)

        with self._unit_of_work:
            # (1) 해시로 찾는다. **술어로 거르지 않은** 행이 온다 — 폐기·사용·만료를
            #     구별해 다른 코드를 내려면 그 행이 필요하다(걸러 버리면 전부 "없는 초대").
            invitation = self._store_invitation_repository.find_by(code_hash=code_hash)
            if invitation is None:
                raise AppException(AuthErrorCode.AUTH_INVITE_INVALID)

            # (2) 초대 한 행으로 판정되는 것은 엔티티가 진다.
            invitation.ensure_usable(now=now)

            # (3) 매장·회원 상태는 다른 엔티티에 걸친 판정이라 도메인 서비스가 진다.
            #     행 자체가 없으면 "그런 초대는 못 쓴다" 로 접는다 — 구 판본도 조인이
            #     한쪽이라도 비면 AUTH_INVITE_INVALID 였다(FK 가 있어 도달은 사실상 없다).
            #     NOTE 이 읽기는 저장값 그대로의 **엄격한 재구성**이라, 깨진 `schedule`
            #     JSONB 를 가진 매장에서는 번역 없는 500 이 난다 — 사장님이 합류 자체를
            #     못 한다. 여기는 **상태**가 필요해 `StoreQueries.exists` 로 피할 수 없다
            #     (`create_store_invitation_usecase` (1) 과 같은 자리다). 뿌리는
            #     `PostgresStoreRepository._store` 이고 복구 경로가 없다 — 08 문서 §D2.
            store = self._store_repository.find(invitation.store_id)
            if store is None:
                raise AppException(AuthErrorCode.AUTH_INVITE_INVALID)
            ensure_invitation_store_active(store.status.value)

            member = self._member_repository.find(member_id)
            if member is None:
                raise AppException(AuthErrorCode.AUTH_INVITE_INVALID)
            ensure_invitation_member_allowed(member.status, member.withdrawn_at)

            # (4) 소진 표시. 콜백 안의 `use` 가 **잠긴 행 위에서** `ensure_usable` 을 다시
            #     걸므로, (2)와 여기 사이에 다른 소비가 끼어들면 그쪽이 거절된다 — 같은
            #     키로 두 소속이 생기지 않는다.
            self._store_invitation_repository.update(invitation.id, lambda entity: entity.use(now=now))

            # (5) 소속 부여. **엔티티 팩토리도 재활성 분기도 그 조립이 쥔다** — 여기서
            #     `Membership.grant` 를 직접 세우면 `membership_grants` 와 규칙이 갈린다.
            #     경계를 안 여는 쪽을 부른다: 이 블록이 이미 그 경계다(모듈 docstring).
            membership = grant_in_transaction(
                self._membership_repository,
                member_id=member_id,
                store_id=invitation.store_id,
                role=invitation.invite_role,
                now=now,
            )

            # (6) 방금 읽은 매장·회원 + 방금 만든 소속으로 컨텍스트를 조립한다(위 ⚠️).
            context = SessionContextView(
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
        return context
