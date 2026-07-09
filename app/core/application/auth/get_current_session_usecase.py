from app.core.application.auth.current_session import (
    build_current_session,
    ensure_access_claim_matches_context,
    ensure_session_context_allowed,
    require_dependencies,
)
from app.core.ports.auth_repository import AuthRepository
from app.core.ports.auth_token import TokenVerifier


class GetCurrentSessionUsecase:
    def __init__(
        self,
        repository: AuthRepository | None = None,
        token_verifier: TokenVerifier | None = None,
    ):
        self.repository = repository
        self.token_verifier = token_verifier

    def execute(self, access_token: str, *, allow_inactive_store: bool = False):
        require_dependencies(self.repository, self.token_verifier)

        claims = self.token_verifier.verify_access_token(access_token)
        context = ensure_session_context_allowed(
            self.repository.find_active_membership_context_by_member_id_and_store_id(
                claims.member_id,
                claims.store_id,
            ),
            require_active_store=not allow_inactive_store,
        )
        ensure_access_claim_matches_context(claims, context)
        return build_current_session(context)
