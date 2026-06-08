from app.common.error import AppException, AuthErrorCode
from app.core.application.auth.current_session import require_dependencies, utc_now
from app.core.ports.auth_repository import AuthRepository
from app.core.ports.auth_token import TokenVerifier


class LogoutUsecase:
    def __init__(
        self,
        repository: AuthRepository | None = None,
        token_verifier: TokenVerifier | None = None,
        *,
        clock=utc_now,
    ):
        self.repository = repository
        self.token_verifier = token_verifier
        self.clock = clock

    def execute(self, request):
        require_dependencies(self.repository, self.token_verifier)

        now = self.clock()
        claims = self.token_verifier.verify_refresh_token(request.refresh_token)
        row = self.repository.find_refresh_token(claims.token_id)
        if row is None or row.id != claims.token_id or row.member_id != claims.member_id:
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)
        if row.expires_at <= now:
            raise AppException(AuthErrorCode.AUTH_TOKEN_EXPIRED)
        if row.revoked_at is None:
            self.repository.revoke_refresh_token(claims.token_id)
        return {"logged_out": True}
