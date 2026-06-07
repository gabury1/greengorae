"""DEVELOPMENT TEST ONLY.

Remove this module and its route/container wiring before production deployment.
"""

from app.common.error import AppException, AuthErrorCode
from app.core.application.auth.current_session import (
    ACCESS_TOKEN_TTL,
    REFRESH_TOKEN_TTL,
    ensure_session_context_allowed,
    issue_session_token_pair,
    require_dependencies,
    utc_now,
)
from app.core.ports.auth_repository import AuthRepository
from app.core.ports.auth_token import TokenIssuer


class DevAuthTokenUsecase:
    def __init__(
        self,
        repository: AuthRepository | None = None,
        token_issuer: TokenIssuer | None = None,
        *,
        enabled: bool = False,
        clock=utc_now,
        token_id_factory=None,
        access_token_ttl=ACCESS_TOKEN_TTL,
        refresh_token_ttl=REFRESH_TOKEN_TTL,
    ):
        self.repository = repository
        self.token_issuer = token_issuer
        self.enabled = enabled
        self.clock = clock
        self.token_id_factory = token_id_factory
        self.access_token_ttl = access_token_ttl
        self.refresh_token_ttl = refresh_token_ttl

    def execute(self, request):
        if not self.enabled:
            raise AppException(AuthErrorCode.AUTH_DEV_TOKEN_DISABLED)
        require_dependencies(self.repository, self.token_issuer)

        if request.member_id is None and request.store_id is None:
            context = self.repository.ensure_dev_membership_context()
        elif request.member_id is None or request.store_id is None:
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)
        else:
            context = self.repository.find_active_membership_context_by_member_id_and_store_id(
                request.member_id,
                request.store_id,
            )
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
        return {
            "member_id": str(context.member.id),
            "store_id": str(context.store.id),
            "store_role": context.membership.store_role,
            "membership_status": context.membership.status,
            "access_token": access_token,
            "refresh_token": refresh_token,
        }
