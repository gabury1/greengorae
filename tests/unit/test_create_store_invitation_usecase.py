from datetime import datetime, timezone
from uuid import UUID

from app.core.application.membership.create_store_invitation_usecase import (
    _CONNECTION_KEY_ALPHABET,
    CreateStoreInvitationUsecase,
)
from app.core.application.membership.revoke_store_invitation_usecase import (
    RevokeStoreInvitationUsecase,
)

STORE_ID = UUID("22222222-2222-7222-8222-222222222222")
MEMBER_ID = "33333333-3333-7333-8333-333333333333"


class FakeMemberRepository:
    def __init__(self):
        self.calls = []

    def create_store_invitation(
        self,
        store_id,
        connection_key,
        invite_role,
        expires_at,
        created_by_member_id,
    ):
        self.calls.append(
            {
                "store_id": store_id,
                "connection_key": connection_key,
                "invite_role": invite_role,
                "expires_at": expires_at,
                "created_by_member_id": created_by_member_id,
            }
        )

    def revoke_active_store_invitation(self, store_id, invite_role):
        self.calls.append(
            {
                "store_id": store_id,
                "invite_role": invite_role,
            }
        )
        return 1


def test_execute_generates_typeable_key_and_persists_hash_inputs():
    repo = FakeMemberRepository()
    usecase = CreateStoreInvitationUsecase(repo)

    result = usecase.execute(STORE_ID, MEMBER_ID)

    # 반환 키: 8자, 헷갈리는 문자 없는 대문자/숫자만
    assert len(result.connection_key) == 8
    assert all(ch in _CONNECTION_KEY_ALPHABET for ch in result.connection_key)
    assert result.invite_role == "owner"
    assert result.store_id == STORE_ID
    assert result.expires_at.tzinfo is not None
    assert result.expires_at > datetime.now(timezone.utc)

    # repo에는 평문 키 그대로 넘기고(해시는 repo 책임), member id만 UUID로 변환해 전달
    call = repo.calls[0]
    assert call["connection_key"] == result.connection_key
    assert call["store_id"] == STORE_ID
    assert call["created_by_member_id"] == UUID(MEMBER_ID)
    assert call["invite_role"] == "owner"


def test_execute_allows_null_created_by_member():
    repo = FakeMemberRepository()
    usecase = CreateStoreInvitationUsecase(repo)

    usecase.execute(STORE_ID, None)

    assert repo.calls[0]["created_by_member_id"] is None


def test_execute_generates_unique_keys_per_call():
    repo = FakeMemberRepository()
    usecase = CreateStoreInvitationUsecase(repo)

    keys = {usecase.execute(STORE_ID, MEMBER_ID).connection_key for _ in range(20)}

    assert len(keys) == 20


def test_revoke_execute_revokes_owner_key():
    repo = FakeMemberRepository()
    usecase = RevokeStoreInvitationUsecase(repo)

    result = usecase.execute(STORE_ID)

    assert result.store_id == STORE_ID
    assert result.invite_role == "owner"
    assert result.revoked_count == 1
    assert repo.calls[0] == {
        "store_id": STORE_ID,
        "invite_role": "owner",
    }
