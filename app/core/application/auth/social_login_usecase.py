import logging

from app.core.application.auth.current_session import (
    ACCESS_TOKEN_TTL,
    JOIN_STORE_TOKEN_TTL,
    REFRESH_TOKEN_TTL,
    ensure_member_allowed,
    ensure_session_context_allowed,
    issue_session_token_pair,
    require_dependencies,
    utc_now,
)
from app.core.ports.auth_repository import AuthRepository
from app.core.ports.auth_token import JoinStoreTokenClaims, TokenIssuer
from app.core.ports.social_auth import SocialCredential, SocialProviderVerifier

logger = logging.getLogger(__name__)


class SocialLoginUsecase:
    def __init__(
        self,
        repository: AuthRepository | None = None,
        social_verifier: SocialProviderVerifier | None = None,
        token_issuer: TokenIssuer | None = None,
        *,
        clock=utc_now,
        token_id_factory=None,
        access_token_ttl=ACCESS_TOKEN_TTL,
        refresh_token_ttl=REFRESH_TOKEN_TTL,
        join_store_token_ttl=JOIN_STORE_TOKEN_TTL,
    ):
        self.repository = repository
        self.social_verifier = social_verifier
        self.token_issuer = token_issuer
        self.clock = clock
        self.token_id_factory = token_id_factory
        self.access_token_ttl = access_token_ttl
        self.refresh_token_ttl = refresh_token_ttl
        self.join_store_token_ttl = join_store_token_ttl

    def execute(self, request):
        require_dependencies(self.repository, self.social_verifier, self.token_issuer)

        account = self.social_verifier.verify(
            SocialCredential(
                provider=request.provider,
                credential_type=request.credential_type,
                credential=request.credential,
                raw_nonce=getattr(request, "raw_nonce", None),
                provider_client_id=getattr(request, "provider_client_id", None),
            )
        )
        member = self.repository.find_or_create_member_by_oauth(
            account.provider,
            account.oauth_subject,
            account.email,
            account.display_name,
            account.email_verified,
        )
        ensure_member_allowed(member)

        logger.info(
            "소셜 계정 인증 완료",
            extra={"_obs": {
                "event": "auth_member_resolved",
                "log_group": "audit",
                "payload": {
                    "provider": account.provider,
                    "member_id": str(member.id),
                },
            }},
        )

        context = self.repository.find_active_membership_context_by_member_id(member.id)
        if context is None:
            join_store_token = self.token_issuer.issue_join_store_token(
                JoinStoreTokenClaims(
                    member_id=member.id,
                    expires_at=self.clock() + self.join_store_token_ttl,
                )
            )
            return {
                "member_id": str(member.id),
                "store_id": None,
                "store_role": None,
                "membership_status": "none",
                "requires_store_invite": True,
                "join_store_token": join_store_token,
                "access_token": None,
                "refresh_token": None,
            }

        context = ensure_session_context_allowed(context)
        access_token, refresh_token = issue_session_token_pair(
            self.repository,
            self.token_issuer,
            context,
            self.clock(),
            self.token_id_factory,
            self.access_token_ttl,
            self.refresh_token_ttl,
        )
        logger.info(
            "로그인 성공",
            extra={"_obs": {
                "event": "auth_login_success",
                "log_group": "audit",
                "payload": {
                    "member_id": str(context.member.id),
                    "store_id": str(context.store.id),
                    "store_role": context.membership.store_role,
                    "provider": account.provider,
                },
            }},
        )
        return {
            "member_id": str(context.member.id),
            "store_id": str(context.store.id),
            "store_role": context.membership.store_role,
            "membership_status": context.membership.status,
            "requires_store_invite": False,
            "join_store_token": None,
            "access_token": access_token,
            "refresh_token": refresh_token,
        }
