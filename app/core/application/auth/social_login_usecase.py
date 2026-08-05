"""application · Usecase — 소셜 로그인 한 번으로 세션 또는 매장 가입 토큰까지 낸다.

제공자가 준 자격증명을 회원으로 환원한 뒤, **그 회원에게 매장 소속이 있는지로 흐름을 가른다**
— 있으면 세션 토큰쌍, 없으면 가입 토큰이다. 갈래가 담는 값이 달라 결과 타입도 둘로 나뉜다.

- 소셜 검증 → 회원 확정(없으면 가입) → 소속 조회 → 갈래에 따라 발급.
- 판정은 짓지 않는다. 계정이 쓸 수 있는 상태인지는 `Member.is_usable()` 이, 세션을 열어도
  되는지는 `SessionTokenService` 가 부르는 게이트가 진다.
- 트랜잭션을 열지 않는다. 회원 확정도 refresh 행 교체도 각자의 포트가 한 덩어리로 진다.
- NOTE **갈래를 여기가 지는 것은 2026-08-04 부터다.** 전에는 도메인의 `grant_tokens` 가
  들고 있었는데 호출부가 여기 하나뿐이라 올리고 걷었다(위임 껍데기 둘이 함께 사라졌다).
"""

import logging

from datetime import datetime
from typing import Callable

from app.common.clock import utc_now
from app.common.error.app_exception import AppException
from app.common.error.errorcode.auth_error_code import AuthErrorCode
from app.core.application.auth.helpers.session_builder import session_issued
from app.core.domain.services.auth.session_token_service import SessionTokenService
from app.core.ports.contracts.session import SessionIssued, StoreJoinRequired
from app.core.domain.models.member.member import Member
from app.core.ports.queries.session_queries import SessionQueries
from app.core.ports.repositories.member_repository import MemberRepository
from app.core.ports.external.social_auth import (
    OAuthCredentialType,
    SocialCredential,
    SocialProviderVerifier,
)
from app.core.domain.models.member.member import OauthProvider

logger = logging.getLogger(__name__)


class SocialLoginUsecase:
    def __init__(
        self,
        member_repository: MemberRepository,
        session_queries: SessionQueries,
        social_verifier: SocialProviderVerifier,
        session_token_service: SessionTokenService,
        *,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.member_repository = member_repository
        self.session_queries = session_queries
        self.social_verifier = social_verifier
        self.session_token_service = session_token_service
        # 시각만 주입한다 — TTL·id 팩토리는 발급 서비스의 정책이라 그쪽 생성자가 진다.
        self.clock = clock

    def execute(
        self,
        *,
        provider: OauthProvider,
        credential_type: OAuthCredentialType,
        credential: str,
        raw_nonce: str | None = None,
        provider_client_id: str | None = None,
    ) -> SessionIssued | StoreJoinRequired:
        """소셜 자격증명 한 장으로 로그인을 끝낸다 — 소속이 있으면 세션, 없으면 가입 토큰.

        1. 소셜 검증기 포트로 자격증명을 제공자 계정으로 환원한다.
        2. 그 계정으로 회원 정본을 확정한다 — 없으면 `MemberRepository.claim` 이 만든다.
        3. 계정이 쓸 수 있는 상태인지 `Member.is_usable()` 로 본다.
        4. 조회 포트로 활성 소속을 찾는다. 없으면 `None` 이고, 그것이 갈림길이다.
        5. 소속이 없으면 `SessionTokenService.issue_join_store` 로 가입 토큰만 준다.
        6. 있으면 `issue_session` 으로 토큰쌍을 발급하고 신원을 얹어 결과로 세운다.

        Args:
            provider: 소셜 제공자. 회원 정본의 `oauth_provider` 가 되므로 닫힌 어휘다.
            credential_type: 제공자가 준 자격의 종류(id_token·code 등).
            credential: 검증 대상 자격증명 원문.
            raw_nonce: 제공자가 nonce 를 요구할 때만 있다. 없으면 검증기가 건너뛴다.
            provider_client_id: 제공자가 aud 대조를 요구할 때만 있다.
        Returns:
            소속이 있으면 `SessionIssued`(토큰쌍 + 신원), 없으면 `StoreJoinRequired`
            (회원 id + 가입 토큰). 둘은 담는 값이 달라 한 형태로 합치지 않는다 — 전에는
            같은 dict 8키를 공유하느라 `membership_status="none"` 이라는 없는 상태값을
            지어내야 했다. HTTP 응답 모양으로 옮기는 것은 라우터 몫이다.
        Raises:
            AppException: 계정이 정지·탈퇴 상태면 `AUTH_MEMBER_NOT_ALLOWED`. 소속은 있는데
                열 수 없는 상태(비활성 소속·연결 불가 매장)면 발급 서비스의 게이트가 던진다.
        """
        # 1 위조·만료 판정은 제공자 규격이라 어댑터 뒤에 있다. 여기는 결과만 받는다.
        account = self.social_verifier.verify(
            SocialCredential(
                provider=provider,
                credential_type=credential_type,
                credential=credential,
                raw_nonce=raw_nonce,
                provider_client_id=provider_client_id,
            )
        )

        # 2 `claim` 은 (제공자, subject) 로 찾고 없을 때만 넣는다. 신규면 **여기가 되돌릴 수
        #   없는 지점이고**, 아는 신원이면 넘긴 엔티티를 버려 아무것도 덮지 않는다.
        member = self.member_repository.claim(
            Member.register(
                oauth_provider=account.provider,
                oauth_subject=account.oauth_subject,
                name=account.display_name,
                email=account.email,
                now=self.clock(),
            )
        )

        # 3 계정 수준 게이트. 소속·매장 수준은 아래 발급 서비스가 본다.
        if not member.is_usable():
            raise AppException(AuthErrorCode.AUTH_MEMBER_NOT_ALLOWED)

        logger.info(
            "소셜 계정 인증 완료",
            extra={
                "_obs": {
                    "event": "auth_member_resolved",
                    "log_group": "audit",
                    "payload": {
                        "provider": account.provider,
                        "member_id": str(member.id),
                    },
                }
            },
        )

        # 4 로그인은 어느 매장으로 들어올지 지정하지 않으므로 store_id 없이 조회한다 —
        #   활성 소속이 여럿이면 저장소가 **가장 먼저 소속된 매장**을 고른다(1108990).
        context = self.session_queries.find_first_store_session_context(member.id)

        # 5 소속이 없는 것은 실패가 아니라 갈림길이다 — 가입 토큰만 주고 여기서 끝낸다.
        if context is None:
            return StoreJoinRequired(
                member_id=member.id,
                join_store_token=self.session_token_service.issue_join_store(member.id, now=self.clock()),
            )

        # 6 게이트·발급·refresh 행 교체가 이 한 문장 뒤에 있다(`SessionTokenService`).
        tokens = self.session_token_service.issue_session(context, now=self.clock())
        result = session_issued(context, tokens)

        logger.info(
            "로그인 성공",
            extra={
                "_obs": {
                    "event": "auth_login_success",
                    "log_group": "audit",
                    "payload": {
                        "member_id": str(result.member_id),
                        "store_id": str(result.store_id),
                        "store_role": result.store_role,
                        "provider": account.provider,
                    },
                }
            },
        )
        return result
