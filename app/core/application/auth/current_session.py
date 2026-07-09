from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from app.common.error import AppException, AuthErrorCode
from app.core.ports.auth_repository import AuthMember, AuthMembershipContext, AuthRepository
from app.core.ports.auth_token import AccessTokenClaims, RefreshTokenClaims, TokenIssuer


ACCESS_TOKEN_TTL = timedelta(minutes=15)
REFRESH_TOKEN_TTL = timedelta(days=60)
JOIN_STORE_TOKEN_TTL = timedelta(minutes=10)


class CurrentSession(dict):
    def __init__(
        self,
        member_id: str,
        store_id: str,
        store_role: str,
        auth_me_data: dict | None = None,
    ):
        super().__init__(auth_me_data or {})
        self.member_id = member_id
        self.store_id = store_id
        self.store_role = store_role


def utc_now() -> datetime:
    return datetime.now(UTC)


def require_dependencies(*dependencies: object | None) -> None:
    if any(dependency is None for dependency in dependencies):
        raise AppException(AuthErrorCode.AUTH_NOT_IMPLEMENTED)


def ensure_member_allowed(member: AuthMember) -> None:
    if member.status != "active" or member.withdrawn_at is not None:
        raise AppException(AuthErrorCode.AUTH_MEMBER_NOT_ALLOWED)


def ensure_session_context_allowed(
    context: AuthMembershipContext | None,
    *,
    require_active_store: bool = True,
) -> AuthMembershipContext:
    if context is None:
        raise AppException(AuthErrorCode.AUTH_MEMBERSHIP_NOT_FOUND)
    ensure_member_allowed(context.member)
    if context.membership.status != "active":
        raise AppException(AuthErrorCode.AUTH_MEMBERSHIP_NOT_FOUND)
    # 연결 키는 ONBOARDING 매장에서 발급/소비되므로 세션도 ONBOARDING까지 허용한다.
    # (INACTIVE/ARCHIVED는 계속 거부 — 소비 게이트와 동일한 기준)
    if require_active_store and context.store.status not in ("ACTIVE", "ONBOARDING"):
        raise AppException(AuthErrorCode.AUTH_STORE_NOT_ACTIVE)
    return context


def ensure_access_claim_matches_context(
    claims: AccessTokenClaims,
    context: AuthMembershipContext,
) -> None:
    if claims.store_id != context.store.id or claims.store_role != context.membership.store_role:
        raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)


def auth_me_data(context: AuthMembershipContext) -> dict:
    return {
        "member": {
            "id": str(context.member.id),
            "email": context.member.email or "",
            "display_name": context.member.name or "",
            "provider": context.member.oauth_provider,
        },
        "store": {
            "id": str(context.store.id),
            "name": context.store.name,
            "address": context.store.address,
        },
        "membership": {
            "role": context.membership.store_role,
            "status": context.membership.status,
        },
    }


def build_current_session(context: AuthMembershipContext) -> CurrentSession:
    return CurrentSession(
        member_id=str(context.member.id),
        store_id=str(context.store.id),
        store_role=context.membership.store_role,
        auth_me_data=auth_me_data(context),
    )


def issue_session_token_pair(
    repository: AuthRepository,
    token_issuer: TokenIssuer,
    context: AuthMembershipContext,
    now: datetime,
    token_id_factory: Callable[[], UUID] | None = uuid4,
    access_token_ttl: timedelta = ACCESS_TOKEN_TTL,
    refresh_token_ttl: timedelta = REFRESH_TOKEN_TTL,
) -> tuple[str, str]:
    token_id_factory = token_id_factory or uuid4
    access_claims = AccessTokenClaims(
        member_id=context.member.id,
        store_id=context.store.id,
        store_role=context.membership.store_role,
        expires_at=now + access_token_ttl,
    )
    refresh_claims = RefreshTokenClaims(
        token_id=token_id_factory(),
        member_id=context.member.id,
        expires_at=now + refresh_token_ttl,
    )
    access_token = token_issuer.issue_access_token(access_claims)
    refresh_token = token_issuer.issue_refresh_token(refresh_claims)
    repository.create_refresh_token(
        refresh_claims.token_id,
        refresh_claims.member_id,
        refresh_claims.expires_at,
    )
    return access_token, refresh_token
