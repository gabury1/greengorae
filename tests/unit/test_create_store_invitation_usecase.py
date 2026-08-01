"""연결 키 발급·폐기 유스케이스 단위 테스트.

2026-08-01 전환으로 **해싱이 유스케이스로 왔다.** 원자 `issue(invitation: StoreInvitation)`
가 엔티티를 받게 되면서 `code_hash` 는 엔티티가 들고 오는 값이 됐고, 원본 키를 만드는 자리가
여기라 대조 형태로 옮기는 자리도 여기다. 그래서 이 테스트는 "평문 키를 그대로 넘겼나" 대신
**"반환한 평문 키가 저장된 해시와 실제로 짝인가"** 를 잰다 — 그 짝이 깨지면 발급한 키로
합류가 안 되는데, 예외도 로그도 없이 AUTH_INVITE_INVALID 만 나온다.
"""

from datetime import datetime, timedelta, timezone
from uuid import UUID

from app.core.application.membership.create_store_invitation_usecase import (
    _CONNECTION_KEY_ALPHABET,
    CreateStoreInvitationUsecase,
)
from app.core.application.membership.revoke_store_invitation_usecase import (
    RevokeStoreInvitationUsecase,
)
from app.core.domain.services.member.invite_code import hash_invite_code

STORE_ID = UUID("22222222-2222-7222-8222-222222222222")
MEMBER_ID = "33333333-3333-7333-8333-333333333333"
SECRET = "test-invite-secret"
NOW = datetime(2026, 7, 9, tzinfo=timezone.utc)


def clock() -> datetime:
    return NOW


class FakeStoreInvitationRepository:
    def __init__(self):
        self.issued = []
        self.revoked = []

    def issue(self, invitation):
        self.issued.append(invitation)

    def revoke(self, *, store_id, invite_role):
        self.revoked.append({"store_id": store_id, "invite_role": invite_role})
        return 1


def _usecase(repo):
    return CreateStoreInvitationUsecase(repo, invite_code_hash_secret=SECRET, clock=clock)


def test_execute_generates_typeable_key_and_stores_its_hash():
    repo = FakeStoreInvitationRepository()

    result = _usecase(repo).execute(STORE_ID, MEMBER_ID)

    # 반환 키: 8자, 헷갈리는 문자 없는 대문자/숫자만
    assert len(result.connection_key) == 8
    assert all(ch in _CONNECTION_KEY_ALPHABET for ch in result.connection_key)
    assert result.invite_role == "owner"
    assert result.store_id == STORE_ID
    assert result.expires_at.tzinfo is not None
    assert result.expires_at == NOW + timedelta(days=7)

    # 저장소에는 **엔티티**가 간다. 평문 키는 어디에도 안 실리고 해시만 남는다.
    invitation = repo.issued[0]
    assert invitation.store_id == STORE_ID
    assert invitation.created_by_member_id == UUID(MEMBER_ID)
    assert invitation.invite_role == "owner"
    assert invitation.expires_at == result.expires_at
    # 발급 쪽과 소비 쪽이 같은 함수를 쓰는지 — 여기가 갈리면 무증상으로 합류가 막힌다.
    assert invitation.code_hash == hash_invite_code(result.connection_key, secret=SECRET)
    assert result.connection_key not in invitation.code_hash
    # 엔티티는 앱 시계로 `created_at` 을 채워 온다. **어댑터가 그 값을 안 쓴다**는 것이 계약이고
    # (30초 쿨다운이 DB 시계와 비교한다), 그 사실은 `_ATOMIC_CREATE_SLOTS` 래칫이 잰다.
    assert invitation.created_at == NOW


def test_execute_allows_null_created_by_member():
    repo = FakeStoreInvitationRepository()

    _usecase(repo).execute(STORE_ID, None)

    assert repo.issued[0].created_by_member_id is None


def test_execute_generates_unique_keys_per_call():
    repo = FakeStoreInvitationRepository()
    usecase = _usecase(repo)

    keys = {usecase.execute(STORE_ID, MEMBER_ID).connection_key for _ in range(20)}

    assert len(keys) == 20
    # 키가 다르면 해시도 달라야 한다 — 같은 시크릿으로 같은 값이 나오면 대조가 무의미해진다.
    assert len({invitation.code_hash for invitation in repo.issued}) == 20


def test_revoke_execute_revokes_owner_key():
    repo = FakeStoreInvitationRepository()
    usecase = RevokeStoreInvitationUsecase(repo)

    result = usecase.execute(STORE_ID)

    assert result.store_id == STORE_ID
    assert result.invite_role == "owner"
    assert result.revoked_count == 1
    assert repo.revoked[0] == {
        "store_id": STORE_ID,
        "invite_role": "owner",
    }
