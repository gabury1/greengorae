from datetime import datetime
from typing import Protocol, runtime_checkable
from uuid import UUID

# DTO 정의는 ports/dto/auth.py로 이관됨(O3-0, move-only, §4-2/§8 precondition 3).
# 기존 소비자(`from app.core.ports.auth_repository import AuthMember` 등)가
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
    def find_or_create_member_by_oauth(
        self,
        oauth_provider: OAuthProvider,
        oauth_subject: str,
        email_normalized: str | None,
        name: str | None,
        resolved_name: str,
        can_claim: bool,
    ) -> AuthMember: ...

    def find_active_membership_context_by_member_id(
        self,
        member_id: UUID,
    ) -> AuthMembershipContext | None: ...

    def find_active_membership_context_by_member_id_and_store_id(
        self,
        member_id: UUID,
        store_id: UUID,
    ) -> AuthMembershipContext | None: ...

    def ensure_dev_membership_context(self) -> AuthMembershipContext: ...

    def use_invitation_to_create_membership(
        self,
        member_id: UUID,
        invite_code: str,
    ) -> AuthMembershipContext: ...

    def create_store_invitation(
        self,
        store_id: UUID,
        connection_key: str,
        invite_role: StoreRole,
        expires_at: datetime,
        created_by_member_id: UUID | None,
    ) -> None: ...

    def revoke_active_store_invitation(
        self,
        store_id: UUID,
        invite_role: StoreRole,
    ) -> int: ...

    def create_refresh_token(
        self,
        token_id: UUID,
        member_id: UUID,
        expires_at: datetime,
    ) -> AuthRefreshToken: ...

    def find_refresh_token(self, token_id: UUID) -> AuthRefreshToken | None: ...

    def rotate_refresh_token(
        self,
        current_token_id: UUID,
        next_token_id: UUID,
        member_id: UUID,
        expires_at: datetime,
    ) -> AuthRefreshToken: ...

    def revoke_refresh_token(self, token_id: UUID) -> None: ...
