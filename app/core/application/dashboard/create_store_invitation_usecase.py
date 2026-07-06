import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID

from app.core.ports.auth_repository import AuthRepository, StoreInvitationIssued

# Crockford Base32에서 헷갈리는 문자(I·L·O·U)와 0·1을 뺀 30자.
# 전화기로 받아치기 쉽고 대소문자/혼동 오타에 강하다. 16자면 약 78비트.
_CONNECTION_KEY_ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZ23456789"
_CONNECTION_KEY_LENGTH = 16
_INVITE_ROLE = "owner"
_EXPIRES_IN = timedelta(days=7)


def _generate_connection_key() -> str:
    return "".join(
        secrets.choice(_CONNECTION_KEY_ALPHABET) for _ in range(_CONNECTION_KEY_LENGTH)
    )


class CreateStoreInvitationUsecase:
    """매장 연결 키(owner 초대코드) 발급 유즈케이스.

    평문 연결 키를 생성해 repository에 넘기고(저장은 해시만), 평문 키를 한 번만 반환한다.
    소유자 중복·rate limit·매장 부재 검증은 repository 트랜잭션에서 이뤄진다.
    """

    def __init__(self, auth_repository: AuthRepository):
        self._auth_repository = auth_repository

    def execute(self, store_id: UUID, created_by_member_id: str | None) -> StoreInvitationIssued:
        connection_key = _generate_connection_key()
        expires_at = datetime.now(timezone.utc) + _EXPIRES_IN
        created_by = UUID(created_by_member_id) if created_by_member_id else None

        self._auth_repository.create_store_invitation(
            store_id=store_id,
            connection_key=connection_key,
            invite_role=_INVITE_ROLE,
            expires_at=expires_at,
            created_by_member_id=created_by,
        )

        return StoreInvitationIssued(
            store_id=store_id,
            connection_key=connection_key,
            invite_role=_INVITE_ROLE,
            expires_at=expires_at,
        )
