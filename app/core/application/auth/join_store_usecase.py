"""application · Usecase — 초대코드로 매장에 합류하고 그대로 로그인까지 끝낸다.

가입 토큰이 가리키는 회원을 초대코드가 가리키는 매장에 넣고, 방금 만든 소속으로 세션을
연다. **합류와 로그인을 한 흐름으로 잇는 것**이 이 파일이 있는 이유다 — 둘을 나누면
클라이언트가 합류 직후 로그인을 한 번 더 태워야 한다.

- 가입 토큰 검증 → 초대 소비(소속 생성) → 세션 발급 → 감사 로깅.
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
)
from app.core.domain.services.auth.session_token_service import SessionTokenService
from app.core.ports.contracts.session import SessionIssued
from app.core.ports.external.auth_token import TokenVerifier

logger = logging.getLogger(__name__)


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
        3. 방금 만든 컨텍스트를 그대로 `SessionTokenService.issue_session` 에 넘긴다.
        4. 신원을 얹어 결과로 세우고, 합류를 감사 로그에 남긴다.

        Args:
            join_store_token: 소셜 로그인이 소속 없는 회원에게 내준 가입 토큰.
            invite_code: 매장이 발급한 초대코드. 한 번 쓰면 소진된다.
        Returns:
            토큰쌍에 방금 합류한 매장의 신원을 얹은 결과.
        Raises:
            AppException: 가입 토큰이 위조·만료면 `AUTH_TOKEN_INVALID`. 초대코드가 없거나
                이미 쓰였거나 만료면 `AUTH_INVITE_INVALID`(소비 유스케이스가 던진다).
        """
        # 1 위조·만료 판정은 토큰 어댑터 뒤에 있다. 여기는 환원된 클레임만 받는다.
        claims = self.token_verifier.verify_join_store_token(join_store_token)
        # 시각을 한 번만 읽어 초대 소진과 토큰 발급이 같은 값을 쓰게 한다.
        now = self.clock()

        # 2 **되돌릴 수 없는 지점이다.** 트랜잭션 경계는 저쪽의 `UnitOfWork` 가 진다.
        #   `now` 는 초대 소진 시각·소속 엔티티에 쓰이고, `memberships` 의 시각 두 컬럼은
        #   DB 시계를 받는다(그쪽 포트 docstring).
        context = self.redeem_store_invitation_usecase.execute(
            code=invite_code,
            member_id=claims.member_id,
            now=now,
        )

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
