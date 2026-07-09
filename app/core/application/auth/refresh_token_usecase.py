import hashlib
import logging
from uuid import uuid4

from app.common.error import AppException, AuthErrorCode
from app.core.application.auth.current_session import (
    ACCESS_TOKEN_TTL,
    REFRESH_TOKEN_TTL,
    ensure_session_context_allowed,
    require_dependencies,
    utc_now,
)
from app.core.ports.auth_repository import AuthRepository
from app.core.ports.auth_token import (
    AccessTokenClaims,
    RefreshTokenClaims,
    TokenIssuer,
    TokenVerifier,
)

logger = logging.getLogger(__name__)


def _token_id_hash(token_id) -> str:
    """token_id 원문 대신 SHA-256 앞 16자리만 남긴다(감사 상관관계용, 역추적 불가)."""
    return hashlib.sha256(str(token_id).encode()).hexdigest()[:16]


class RefreshTokenUsecase:
    def __init__(
        self,
        repository: AuthRepository | None = None,
        token_service: TokenIssuer | TokenVerifier | None = None,
        *,
        clock=utc_now,
        token_id_factory=uuid4,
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

        now = self.clock()
        claims = self.token_service.verify_refresh_token(request.refresh_token)
        row = self.repository.find_refresh_token(claims.token_id)
        if row is None or row.id != claims.token_id or row.member_id != claims.member_id:
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)
        if row.revoked_at is not None:
            logger.warning(
                "폐기된 refresh 토큰 재사용 감지",
                extra={"_obs": {
                    "event": "auth_token_reuse",
                    "log_group": "security",
                    "payload": {
                        "member_id": str(claims.member_id),
                        "token_id_hash": _token_id_hash(claims.token_id),
                    },
                }},
            )
            raise AppException(AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED)
        if row.expires_at <= now:
            raise AppException(AuthErrorCode.AUTH_TOKEN_EXPIRED)

        context = ensure_session_context_allowed(
            self.repository.find_active_membership_context_by_member_id(claims.member_id)
        )
        next_token_id = self.token_id_factory()
        access_claims = AccessTokenClaims(
            member_id=context.member.id,
            store_id=context.store.id,
            store_role=context.membership.store_role,
            expires_at=now + self.access_token_ttl,
        )
        refresh_claims = RefreshTokenClaims(
            token_id=next_token_id,
            member_id=context.member.id,
            expires_at=now + self.refresh_token_ttl,
        )
        self.repository.rotate_refresh_token(
            claims.token_id,
            refresh_claims.token_id,
            refresh_claims.member_id,
            refresh_claims.expires_at,
        )
        return {
            "access_token": self.token_service.issue_access_token(access_claims),
            "refresh_token": self.token_service.issue_refresh_token(refresh_claims),
        }
