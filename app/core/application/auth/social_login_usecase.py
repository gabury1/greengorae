"""소셜 자격증명을 검증해 회원을 확정하고, 활성 멤버십 유무에 따라 매장 가입 토큰 또는 세션 토큰쌍을 발급하는 유스케이스."""

import logging


from app.common.clock import utc_now
from app.common.error.app_exception import AppException
from app.common.error.errorcode.auth_error_code import AuthErrorCode
from app.core.application.auth.helpers.session_builder import session_issued
from app.core.domain.services.auth.session_token_service import SessionTokenService
from app.core.ports.contracts.session import SessionIssued, StoreJoinRequired
from app.core.domain.models.member.member import Member
from app.core.ports.queries.auth_queries import AuthQueries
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
        auth_queries: AuthQueries,
        social_verifier: SocialProviderVerifier,
        session_tokens: SessionTokenService,
        *,
        # 시각만 주입한다 — TTL·id 팩토리는 발급 서비스의 정책이라 그쪽 생성자가 진다.
        clock=utc_now,
    ):
        """소셜 로그인에 필요한 포트(회원 정본·인증 조회·소셜 검증기·세션 발급)와 시계를 받는다."""
        self.member_repository = member_repository
        self.auth_queries = auth_queries
        self.social_verifier = social_verifier
        self.session_tokens = session_tokens
        self.clock = clock

    # req 는 원시값으로 받는다(HTTP DTO 를 모른다) — 라우터가 request 필드를 풀어 넘긴다.
    # raw_nonce/provider_client_id 는 provider별 선택값이라 기본 None(없어도 안전 통과).
    def execute(
        self,
        *,
        provider: OauthProvider,
        credential_type: OAuthCredentialType,
        credential: str,
        raw_nonce: str | None = None,
        provider_client_id: str | None = None,
    ) -> SessionIssued | StoreJoinRequired:
        """소셜 자격증명을 검증해 회원을 확정하고, 매장 소속 유무에 따라 세션 또는 가입 토큰을 돌려준다.

        반환은 `SessionIssued` 또는 `StoreJoinRequired` 다 — 둘은 담는 값이 달라서 한 형태로
        합치지 않는다(전에는 같은 dict 8키를 공유하느라 `membership_status="none"` 이라는 없는
        상태값을 지어내야 했다). HTTP 응답 모양으로 옮기는 것은 라우터 몫이다.
        """
        account = self.social_verifier.verify(
            SocialCredential(
                provider=provider,
                credential_type=credential_type,
                credential=credential,
                raw_nonce=raw_nonce,
                provider_client_id=provider_client_id,
            )
        )

        member = self.member_repository.claim(
            Member.register(
                oauth_provider=account.provider,
                oauth_subject=account.oauth_subject,
                name=account.display_name,
                email=account.email,
                now=self.clock(),
            )
        )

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

        # 로그인은 어느 매장으로 들어올지 지정하지 않으므로 store_id 없이 조회한다 —
        # 활성 멤버십이 여럿이면 저장소가 **가장 먼저 소속된 매장**을 고른다(1108990).
        # 소속이 없으면 None 이고, 그 갈래를 어떻게 다룰지는 도메인이 정한다.
        context = self.auth_queries.find_active_membership_context_by_member_id(member.id)

        # **갈래는 여기가 진다** — "소속이 있나"로 로그인 시나리오가 갈리기 때문이다.
        # 2026-08-04 전에는 도메인의 `grant_tokens` 가 이 갈래를 들고 있었는데, 그 함수를
        # 쓰는 호출부가 여기 하나뿐이라 갈래를 올리고 걷었다(껍데기 둘이 함께 사라졌다).
        if context is None:
            return StoreJoinRequired(
                member_id=member.id,
                join_store_token=self.session_tokens.issue_join_store(member.id, now=self.clock()),
            )

        tokens = self.session_tokens.issue_session(context, now=self.clock())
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
