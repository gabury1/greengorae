from uuid import UUID

from app.core.ports.auth_repository import (
    AuthRepository,
    StoreInvitationRevoked,
)

_INVITE_ROLE = "owner"


class RevokeStoreInvitationUsecase:
    """매장 owner 연결 키 폐기 유즈케이스."""

    def __init__(self, auth_repository: AuthRepository):
        self._auth_repository = auth_repository

    def execute(self, store_id: UUID) -> StoreInvitationRevoked:
        revoked_count = self._auth_repository.revoke_active_store_invitation(
            store_id=store_id,
            invite_role=_INVITE_ROLE,
        )
        return StoreInvitationRevoked(
            store_id=store_id,
            invite_role=_INVITE_ROLE,
            revoked_count=revoked_count,
        )
