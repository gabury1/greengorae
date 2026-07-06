import logging

from app.core.application.auth.current_session import (
    ACCESS_TOKEN_TTL,
    REFRESH_TOKEN_TTL,
    ensure_session_context_allowed,
    issue_session_token_pair,
    require_dependencies,
    utc_now,
)
from app.core.ports.auth_repository import AuthRepository
from app.core.ports.auth_token import TokenIssuer, TokenVerifier

logger = logging.getLogger(__name__)


class JoinStoreUsecase:
    def __init__(
        self,
        repository: AuthRepository | None = None,
        token_service: TokenIssuer | TokenVerifier | None = None,
        *,
        clock=utc_now,
        token_id_factory=None,
        access_token_ttl=ACCESS_TOKEN_TTL,
        refresh_token_ttl=REFRESH_TOKEN_TTL,
    ):
        self.repository = repository
        self.token_service = token_service
        self.clock = clock
        self.token_id_factory = token_id_factory
        self.access_token_ttl = access_token_ttl
        self.refresh_token_ttl = refresh_token_ttl

    def execute(self, request):
        require_dependencies(self.repository, self.token_service)

        claims = self.token_service.verify_join_store_token(request.join_store_token)
        context = self.repository.use_invitation_to_create_membership(
            claims.member_id,
            request.invite_code,
        )
        context = ensure_session_context_allowed(context)
        access_token, refresh_token = issue_session_token_pair(
            self.repository,
            self.token_service,
            context,
            self.clock(),
            self.token_id_factory,
            self.access_token_ttl,
            self.refresh_token_ttl,
        )
        logger.info(
            "초대코드로 매장 합류",
            extra={"_obs": {
                "event": "auth_store_joined",
                "log_group": "audit",
                "payload": {
                    "member_id": str(context.member.id),
                    "store_id": str(context.store.id),
                    "store_role": context.membership.store_role,
                },
            }},
        )
        return {
            "member_id": str(context.member.id),
            "store_id": str(context.store.id),
            "store_role": context.membership.store_role,
            "membership_status": context.membership.status,
            "access_token": access_token,
            "refresh_token": refresh_token,
        }
