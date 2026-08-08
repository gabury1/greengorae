"""application · Usecase — 연결 키 한 장으로 매장에 합류하고 그대로 로그인까지 끝낸다.

가입 토큰이 가리키는 회원을 연결 키가 가리키는 매장에 넣고, 방금 만든 소속으로 세션을 연다.
**합류와 로그인을 한 흐름으로 잇는 것**이 이 파일이 있는 이유다 — 둘을 나누면 클라이언트가
합류 직후 로그인을 한 번 더 태워야 한다.

- 토큰 검증 → 해시 변환 → 초대 조회 → 초대·매장·회원 판정 → 소진 → 소속 부여 →
  세션 컨텍스트 조립 → 세션 발급 → 감사 로깅.
- 판정은 짓지 않는다: `TokenVerifier` · `InviteCode.hashed` · `StoreInvitation.ensure_usable` ·
  `StoreStatus.is_connectable` · `Member.is_usable` · `MembershipGrantService.grant` ·
  `SessionTokenService` 가 부르는 게이트.
- 트랜잭션은 여기서 열고 **쓰기 둘(소진 · 부여)까지만** 감싼다 — 격리수준이 READ COMMITTED 라
  조회·판정을 같이 감싸도 더 지켜지는 것이 없다. 그래서 부여는 경계를 안 여는 도메인 서비스다.
- NOTE **판정 순서가 곧 에러 코드 계약이다**: 초대(폐기 → 사용 → 만료) → 매장 → 회원.
  바꾸면 같은 요청이 다른 코드를 받는다.
- NOTE 게이트와 쓰기 사이에 창이 있다. 초대는 `update` 콜백의 `use` 가 **잠긴 행 위에서**
  다시 판정해 막히지만, 매장·회원 게이트에는 그 방어가 없다(알고 두는 부채).
- NOTE **두 트랜잭션이 이어 붙는다.** 소속은 만들어졌는데 refresh 행 교체가 실패하면
  "가입은 됐고 로그인만 안 된" 상태가 남는다. 다시 로그인하면 풀리지만 응답은 실패다.
"""

import logging

from datetime import datetime
from typing import Callable

from app.common.clock import utc_now
from app.common.error import AppException, AuthErrorCode, MembershipErrorCode
from app.core.domain.models.member.store_invitation import InviteCode
from app.core.domain.services.auth.session_token_service import SessionTokenService
from app.core.domain.services.membership.membership_grant_service import MembershipGrantService
from app.core.ports.contracts.session import SessionContextView, SessionMemberView, SessionStoreView
from app.core.application.auth.result.session_result import SessionIssuedResult
from app.core.ports.external.auth_token import TokenVerifier
from app.core.ports.repositories.member_repository import MemberRepository
from app.core.ports.repositories.store_invitation_repository import StoreInvitationRepository
from app.core.ports.repositories.store_repository import StoreRepository
from app.core.ports.unit_of_work import UnitOfWork

logger = logging.getLogger(__name__)


class JoinStoreUsecase:
    def __init__(
        self,
        store_invitation_repository: StoreInvitationRepository,
        store_repository: StoreRepository,
        member_repository: MemberRepository,
        membership_grant_service: MembershipGrantService,
        unit_of_work: UnitOfWork,
        token_verifier: TokenVerifier,
        session_token_service: SessionTokenService,
        *,
        invite_code_hash_secret: str,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.store_invitation_repository = store_invitation_repository
        self.store_repository = store_repository
        self.member_repository = member_repository
        self.membership_grant_service = membership_grant_service
        self.unit_of_work = unit_of_work
        self.token_verifier = token_verifier
        self.session_token_service = session_token_service
        # 발급 쪽(`CreateStoreInvitationUsecase`)과 **같은 값**이어야 한다 — 갈리면 발급한
        # 키로 합류가 안 되고, 예외도 로그도 없이 INVITE_INVALID 만 나온다.
        self.invite_code_hash_secret = invite_code_hash_secret
        self.clock = clock

    def execute(self, *, join_store_token: str, invite_code: str) -> SessionIssuedResult:
        """연결 키를 소비해 매장에 합류하고, 그 소속으로 세션을 연다.

        1. 가입 토큰을 검증해 신뢰할 수 있는 회원 id 로 환원한다.
        2. 평문 키를 대조 형태(해시)로 옮겨 초대를 찾는다 — **술어로 거르지 않은** 행이 온다.
           폐기·사용·만료를 구별해 다른 코드를 내려면 그 행이 필요하다.
        3. 초대 한 행의 판정은 엔티티가 진다(폐기 → 사용 → 만료).
        4. 매장·회원을 엔티티로 읽어 상태 게이트를 태운다. 여기까지가 트랜잭션 **밖**이다.
        5. 경계를 연다 — 초대 소진과 소속 부여를 한 덩어리로 묶는다.
           **되돌릴 수 없는 지점이다.**
        6. 방금 읽고 만든 값으로 세션 컨텍스트를 세운다 — **재조회가 없다.**
        7. 세션을 발급하고, 신원을 얹어 결과로 세운 뒤 합류를 감사 로그에 남긴다.

        Args:
            join_store_token: 소셜 로그인이 소속 없는 회원에게 내준 가입 토큰.
            invite_code: 매장이 발급한 **평문** 연결 키. 한 번 쓰면 소진된다.
        Returns:
            토큰쌍에 방금 합류한 매장의 신원을 얹은 결과.
        Raises:
            AppException: 가입 토큰이 위조·만료면 `AUTH_TOKEN_INVALID`.
                초대가 없거나 매장·회원 행이 없으면 `INVITE_INVALID`.
                폐기·사용·만료면 `INVITE_REVOKED` / `..._ALREADY_USED` / `..._EXPIRED`.
                매장이 연결 가능 상태가 아니면 `STORE_NOT_ACTIVE`,
                회원이 쓸 수 없는 상태면 `MEMBER_NOT_ALLOWED`.
        """

        # 1 위조·만료 판정은 토큰 어댑터 뒤에 있다. 여기는 환원된 클레임만 받는다.
        claims = self.token_verifier.verify_join_store_token(join_store_token)
        # 시각을 한 번만 읽어 소진·부여·토큰 발급이 같은 값을 쓰게 한다.
        now = self.clock()

        # 2 원본 → 대조 형태. 해싱 규칙의 정본은 도메인 값객체다.
        code_hash = InviteCode(value=invite_code).hashed(secret=self.invite_code_hash_secret)
        invitation = self.store_invitation_repository.find_by(code_hash=code_hash)
        if invitation is None:
            raise AppException(MembershipErrorCode.INVITE_INVALID)

        # 3 한 행의 판정은 엔티티가 진다 — 폐기 → 사용 → 만료.
        invitation.ensure_usable(now=now)

        # 4 이 순서가 에러 코드 계약이다 — 초대 → 매장 → 회원.
        store = self.store_repository.find(invitation.store_id)
        if store is None:
            raise AppException(MembershipErrorCode.INVITE_INVALID)
        if not store.status.is_connectable:
            raise AppException(AuthErrorCode.STORE_NOT_ACTIVE)
        member = self.member_repository.find(claims.member_id)
        if member is None:
            raise AppException(MembershipErrorCode.INVITE_INVALID)
        if not member.is_usable():
            raise AppException(AuthErrorCode.MEMBER_NOT_ALLOWED)

        # 5 되돌릴 수 없는 지점이다 — 콜백의 `use` 가 잠긴 행 위에서 다시 판정한다.
        with self.unit_of_work:
            self.store_invitation_repository.update(invitation.id, lambda entity: entity.use(now=now))

            # 부여는 경계를 안 여는 도메인 서비스다 — 소진과 갈리면 데이터가 깨진다.
            membership = self.membership_grant_service.grant(
                member_id=claims.member_id,
                store_id=invitation.store_id,
                role=invitation.invite_role,
                now=now,
            )

        # 6 **재조회하지 않는다.** 한 회원이 여러 매장에 동시에 활성일 수 있어 `member_id` 로
        #   다시 고르면 방금 합류한 매장이 아닐 수 있다(다점포·겸직 허용). 값은 전부 위에서
        #   읽고 만든 것이고, 여기서 값을 만들거나 고르지 않는다 — 빈 자리를 지어 채우면
        #   세션이 없는 사실 위에 열린다.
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
            membership=membership,
        )

        # 7 소셜 로그인·개발용 발급과 같은 모양으로 낸다.
        tokens = self.session_token_service.issue_session(context, now=now)
        result = SessionIssuedResult.of(context, tokens)

        logger.info(
            "초대코드로 매장 합류",
            extra={
                "_obs": {
                    "event": "auth_store_joined",
                    "log_group": "audit",  # 합류는 보안 감사 대상 이벤트로 분류.
                    "payload": {
                        "member_id": str(result.member_id),
                        "store_id": str(result.store_id),
                        "store_role": result.store_role,
                    },
                }
            },
        )
        return result
