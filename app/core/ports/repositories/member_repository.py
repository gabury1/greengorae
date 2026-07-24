"""member 도메인(회원 생성·매장 초대·멤버십 생성) outbound 포트 계약."""

from datetime import datetime
from typing import Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.auth.read_models import (
    AuthMember,
    AuthMembershipContext,
    OAuthProvider,
    StoreRole,
)


@runtime_checkable
class MemberRepository(Protocol):
    def find_or_create_member_by_oauth(
        self,
        oauth_provider: OAuthProvider,
        oauth_subject: str,
        email_normalized: str | None,
        name: str | None,
        resolved_name: str,
        can_claim: bool,
    ) -> AuthMember: ...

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
