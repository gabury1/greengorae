"""application · Usecase — 초대코드로 매장에 합류하고 그대로 로그인까지 끝낸다.

가입 토큰이 가리키는 회원을 초대코드가 가리키는 매장에 넣고, 방금 만든 소속으로 세션을
연다. **합류와 로그인을 한 흐름으로 잇는 것**이 이 파일이 있는 이유다 — 둘을 나누면
클라이언트가 합류 직후 로그인을 한 번 더 태워야 한다.

- 가입 토큰 검증 → 초대 소비(소속 생성) → 세션 입력으로 옮겨 담기 → 세션 발급 → 감사 로깅.
- NOTE **소비 결과를 `SessionContextView` 로 세우는 자리가 여기다**(2026-08-06 전환). 전에는
  소비 유스케이스가 그 포트 계약을 직접 조립해 돌려줬다 — 멤버십 갈래가 auth 의 입력 모양을
  손으로 짓고 있었다. 지금은 소비가 자기 결과만 내고, 세션 흐름의 주인인 이 파일이 옮겨
  담는다(`_session_context`).
- 판정은 짓지 않는다. 초대 한 장이 유효한지는 `RedeemStoreInvitationUsecase` 가, 세션을
  열어도 되는지는 `SessionTokenService` 가 부르는 게이트가 진다.
- 트랜잭션을 열지 않는다. 초대 소진과 소속 생성을 한 덩어리로 묶는 일은 소비 유스케이스가
  자기 `UnitOfWork` 로 진다.
- NOTE **두 트랜잭션이 이어 붙는다.** 소속은 만들어졌는데 refresh 행 교체가 실패하면
  "가입은 됐고 로그인만 안 된" 상태가 남는다. 다시 로그인하면 풀리지만 응답은 실패다.
"""

import logging

from datetime import datetime
from typing import Callable

from app.common.clock import utc_now
from app.core.application.auth.helpers.session_builder import session_issued
from app.core.application.membership.redeem_store_invitation_usecase import (
    RedeemStoreInvitationUsecase,
    StoreInvitationRedeemedResult,
)
from app.core.domain.services.auth.session_token_service import SessionTokenService
from app.core.ports.contracts.session import (
    SessionContextView,
    SessionIssued,
    SessionMemberView,
    SessionStoreView,
)
from app.core.ports.external.auth_token import TokenVerifier

logger = logging.getLogger(__name__)


def _session_context(redeemed: StoreInvitationRedeemedResult) -> SessionContextView:
    """초대 소비 결과를 **세션 판정의 입력**으로 옮겨 담는다 — 두 경계 사이의 이음매다.

    소비 유스케이스는 자기 결과(`StoreInvitationRedeemedResult`)만 소유한다. 그 다음 걸음인
    게이트·토큰 발급은 저장소가 만들어 올려 보내는 모양(`SessionContextView`)을 입력으로
    받으므로, 합류 직후처럼 **저장소를 안 거치고 온 값**은 여기서 그 모양으로 세워야 한다.
    조립이 이 파일에 있는 이유는 세션 흐름의 주인이 여기이기 때문이다 — 소비 쪽에 두면
    멤버십 갈래가 auth 의 입력 모양을 손으로 짓게 된다(2026-08-06 전이 그랬다).

    NOTE **재조회하지 않는다.** 활성 소속이 여럿일 수 있어 `member_id` 로 다시 고르면 방금
    합류한 매장이 아닐 수 있다(20260728_0001). 값은 전부 소비 트랜잭션이 읽고 만든 것이다.

    NOTE **필드는 값이 같은 자리끼리만 옮긴다.** 이 함수가 값을 만들거나 고르지 않는다 —
    빈 자리를 지어 채우면 세션이 없는 사실 위에 열린다.
    """
    return SessionContextView(
        member=SessionMemberView(
            id=redeemed.member_id,
            email=redeemed.member_email,
            name=redeemed.member_name,
            oauth_provider=redeemed.member_oauth_provider,
            status=redeemed.member_status,
            withdrawn_at=redeemed.member_withdrawn_at,
        ),
        store=SessionStoreView(
            id=redeemed.store_id,
            name=redeemed.store_name,
            address=redeemed.store_address,
            status=redeemed.store_status,
        ),
        membership=redeemed.membership,
    )


# TODO : 멤버쉽 도메인으로 이관
class JoinStoreUsecase:
    def __init__(
        self,
        redeem_store_invitation_usecase: RedeemStoreInvitationUsecase,
        token_verifier: TokenVerifier,
        session_token_service: SessionTokenService,
        *,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 초대코드 소진·소속 생성은 소비 유스케이스, 세션 발급은 발급 서비스가 진다.
        self.redeem_store_invitation_usecase = redeem_store_invitation_usecase
        # 검증만 받는다. 발급은 서비스가 지므로 `TokenIssuer` 는 여기 오지 않는다.
        self.token_verifier = token_verifier
        self.session_token_service = session_token_service
        # 시각만 주입한다 — TTL·id 팩토리는 발급 서비스의 정책이라 그쪽 생성자가 진다.
        self.clock = clock

    def execute(self, *, join_store_token: str, invite_code: str) -> SessionIssued:
        """초대코드 한 장을 소비해 매장에 넣고, 그 소속으로 세션을 연다.

        1. 가입 토큰을 검증해 신뢰할 수 있는 회원 id 로 환원한다.
        2. 초대 소비를 `RedeemStoreInvitationUsecase` 에 맡긴다 — 코드 소진과 소속 생성이
           거기서 한 트랜잭션으로 묶인다. **되돌릴 수 없는 지점이다.**
        3. 그 결과를 세션 판정의 입력으로 옮겨 담아(`_session_context`) 그대로
           `SessionTokenService.issue_session` 에 넘긴다.
        4. 신원을 얹어 결과로 세우고, 합류를 감사 로그에 남긴다.

        Args:
            join_store_token: 소셜 로그인이 소속 없는 회원에게 내준 가입 토큰.
            invite_code: 매장이 발급한 초대코드. 한 번 쓰면 소진된다.
        Returns:
            토큰쌍에 방금 합류한 매장의 신원을 얹은 결과.
        Raises:
            AppException: 가입 토큰이 위조·만료면 `AUTH_TOKEN_INVALID`. 초대코드가 없거나
                이미 쓰였거나 만료면 `INVITE_INVALID`(소비 유스케이스가 던진다).
        """
        # 1 위조·만료 판정은 토큰 어댑터 뒤에 있다. 여기는 환원된 클레임만 받는다.
        claims = self.token_verifier.verify_join_store_token(join_store_token)
        # 시각을 한 번만 읽어 초대 소진과 토큰 발급이 같은 값을 쓰게 한다.
        now = self.clock()

        # 2 **되돌릴 수 없는 지점이다.** 트랜잭션 경계는 저쪽의 `UnitOfWork` 가 진다.
        #   `now` 는 초대 소진 시각·소속 엔티티에 쓰이고, `memberships` 의 시각 두 컬럼은
        #   DB 시계를 받는다(그쪽 포트 docstring).
        redeemed = self.redeem_store_invitation_usecase.execute(
            code=invite_code,
            member_id=claims.member_id,
            now=now,
        )
        context = _session_context(redeemed)

        # 3 방금 만든 컨텍스트를 그대로 넘긴다. 재조회를 아끼는 것보다 **어느 매장인지 확정된
        #   상태**를 유지하는 것이 크다 — 활성 소속이 여럿일 수 있어 member_id 만으로 다시
        #   고르면 방금 가입한 매장이 아닐 수 있다(20260728_0001).
        tokens = self.session_token_service.issue_session(context, now=now)

        # 4 소셜 로그인·개발용 발급과 같은 모양으로 낸다.
        result = session_issued(context, tokens)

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
