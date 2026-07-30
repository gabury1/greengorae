from datetime import datetime
from typing import Protocol, runtime_checkable
from uuid import UUID

# DTO 정의는 ports/dto/auth.py로 이관됨(O3-0, move-only, §4-2/§8 precondition 3).
# 기존 소비자(`from app.core.ports.repositories.auth_repository import AuthMember` 등)가
# 그대로 동작하도록 여기서 재수출한다.
from app.core.ports.dto.auth import (
    AuthInvitation as AuthInvitation,
    AuthMember as AuthMember,
    AuthMembership as AuthMembership,
    AuthMembershipContext as AuthMembershipContext,
    AuthRefreshToken as AuthRefreshToken,
    AuthStore as AuthStore,
    MemberStatus as MemberStatus,
    MembershipStatus as MembershipStatus,
    OAuthProvider as OAuthProvider,
    StoreInvitationIssued as StoreInvitationIssued,
    StoreInvitationRevoked as StoreInvitationRevoked,
    StoreRole as StoreRole,
    StoreStatus as StoreStatus,
)


@runtime_checkable
class AuthRepository(Protocol):
    def ensure_dev_membership_context(self) -> AuthMembershipContext:
        """DEVELOPMENT TEST ONLY. Remove this dev seed path before production deployment.

        Raises:
            RuntimeError: `dev_seed_fn`이 주입되지 않은 채(container를 거치지 않고)
                호출되면.
        """
        ...

    def create_refresh_token(
        self,
        token_id: UUID,
        member_id: UUID,
        expires_at: datetime,
    ) -> AuthRefreshToken: ...

    def find_refresh_token(self, token_id: UUID) -> AuthRefreshToken | None:
        """Returns:
        해당 token_id의 refresh token이 없으면 None(폐기 여부와 무관하게, 행 자체가
        없을 때만 None — 폐기된 토큰은 `revoked_at`이 채워진 채로 반환된다).
        """
        ...

    def rotate_refresh_token(
        self,
        current_token_id: UUID,
        next_token_id: UUID,
        member_id: UUID,
        expires_at: datetime,
    ) -> AuthRefreshToken:
        """`WHERE id = current_token_id AND revoked_at IS NULL`인 조건부 UPDATE의
        rowcount로 재사용을 판정한다 — 조회 후 검사가 아니라 원자적 CAS다.

        Raises:
            AppException: current_token_id가 존재하지 않거나 이미 폐기됐으면(그
                조건부 UPDATE가 아무 행도 바꾸지 못하면) — 탈취된 토큰의 재사용
                시도로 간주해 AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED.
        """
        ...

    def revoke_refresh_token(self, token_id: UUID) -> None: ...
