from collections.abc import Callable
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from app.core.domain.models.auth.refresh_token import RefreshToken
from app.core.ports.repositories.auth_repository import (
    AuthInvitation,
    AuthMember,
    AuthMembershipContext,
    AuthRefreshToken,
    AuthRepository,
    AuthStore,
)
from app.core.ports.queries.auth_queries import AuthQueries
from app.core.ports.repositories.member_repository import MemberRepository
from app.core.ports.repositories.store_invitation_repository import StoreInvitationRepository
from app.core.ports.repositories.store_scope import UNSET, Unset
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.membership import Membership
from app.core.domain.models.member.member import Member
from app.core.domain.models.member.store_invitation import StoreInvitation
from app.core.ports.external.auth_token import (
    AccessTokenClaims,
    JoinStoreTokenClaims,
    RefreshTokenClaims,
    TokenIssuer,
    TokenVerifier,
)
from app.core.ports.external.social_auth import SocialAccount, SocialCredential, SocialProviderVerifier

NOW = datetime(2026, 7, 28, tzinfo=UTC)


def test_auth_repository_port_models_are_frozen_and_match_auth_docs():
    member_id = uuid4()
    store_id = uuid4()
    membership_id = uuid4()
    invitation_id = uuid4()
    token_id = uuid4()
    now = datetime(2026, 6, 7, 12, 0, tzinfo=UTC)

    member = AuthMember(
        id=member_id,
        email="member@example.com",
        name="Member",
        oauth_provider="kakao",
        status="active",
        withdrawn_at=None,
    )
    store = AuthStore(
        id=store_id,
        name="A PC",
        address="Seoul",
        status="ACTIVE",
    )
    membership = Membership(
        id=membership_id,
        member_id=member_id,
        store_id=store_id,
        store_role="owner",
        status="active",
        created_at=NOW,
        updated_at=NOW,
    )
    context = AuthMembershipContext(
        member=member,
        store=store,
        membership=membership,
    )
    invitation = AuthInvitation(
        id=invitation_id,
        store_id=store_id,
        invite_role="staff",
        expires_at=now,
        revoked_at=None,
        used_at=None,
    )
    refresh_token = AuthRefreshToken(
        id=token_id,
        member_id=member_id,
        expires_at=now,
        revoked_at=None,
    )

    assert tuple(AuthMember.__dataclass_fields__) == (
        "id",
        "email",
        "name",
        "oauth_provider",
        "status",
        "withdrawn_at",
    )
    assert tuple(AuthStore.__dataclass_fields__) == ("id", "name", "address", "status")
    # 소속은 읽기 모델이 아니라 엔티티다(2026-08-05) — 필드 목록은 `Membership` 이 진다.
    assert tuple(AuthMembershipContext.__dataclass_fields__) == (
        "member",
        "store",
        "membership",
    )
    assert tuple(AuthInvitation.__dataclass_fields__) == (
        "id",
        "store_id",
        "invite_role",
        "expires_at",
        "revoked_at",
        "used_at",
    )
    assert tuple(AuthRefreshToken.__dataclass_fields__) == (
        "id",
        "member_id",
        "expires_at",
        "revoked_at",
    )

    with pytest.raises(FrozenInstanceError):
        member.status = "suspended"

    assert context.store.id == store_id
    assert invitation.invite_role == "staff"
    assert refresh_token.id == token_id


def test_auth_token_and_social_port_models_are_frozen_and_use_internal_claim_names():
    member_id = uuid4()
    store_id = uuid4()
    token_id = uuid4()
    expires_at = datetime(2030, 6, 7, 12, 15, tzinfo=UTC)

    access_claims = AccessTokenClaims(
        member_id=member_id,
        store_id=store_id,
        store_role="manager",
        expires_at=expires_at,
    )
    refresh_claims = RefreshTokenClaims(
        token_id=token_id,
        member_id=member_id,
        expires_at=expires_at,
    )
    join_claims = JoinStoreTokenClaims(
        member_id=member_id,
        expires_at=expires_at,
    )
    social_account = SocialAccount(
        provider="google",
        oauth_subject="provider-subject",
        email=None,
        display_name=None,
    )
    social_credential = SocialCredential(
        provider="apple",
        credential_type="authorization_code",
        credential="provider-credential",
        raw_nonce="raw-nonce",
        provider_client_id="com.greengorae.store",
    )

    assert tuple(AccessTokenClaims.__dataclass_fields__) == (
        "member_id",
        "store_id",
        "store_role",
        "expires_at",
    )
    assert tuple(RefreshTokenClaims.__dataclass_fields__) == (
        "token_id",
        "member_id",
        "expires_at",
    )
    assert tuple(JoinStoreTokenClaims.__dataclass_fields__) == (
        "member_id",
        "expires_at",
    )
    assert tuple(SocialAccount.__dataclass_fields__) == (
        "provider",
        "oauth_subject",
        "email",
        "display_name",
        "email_verified",
    )
    assert tuple(SocialCredential.__dataclass_fields__) == (
        "provider",
        "credential_type",
        "credential",
        "raw_nonce",
        "provider_client_id",
    )

    with pytest.raises(FrozenInstanceError):
        access_claims.store_role = "viewer"

    assert refresh_claims.token_id == token_id
    assert join_claims.member_id == member_id
    assert social_account.email is None
    assert social_credential.raw_nonce == "raw-nonce"
    assert social_credential.provider_client_id == "com.greengorae.store"


class FakeMemberRepository:
    """정본 `MemberRepository` 의 구조적 구현 — 슬롯 셋(원자 `claim` + R + U)뿐이다.

    2026-08-01 전환 전에는 이 더블에 초대 발급·폐기·소비까지 넷이 더 있었다. 그 넷은
    `store_invitations` 엔티티의 연산이라 `StoreInvitationRepository` 로 갈라졌다(아래
    `FakeStoreInvitationRepository`).
    """

    def claim(self, member: Member) -> Member:
        return member

    def find(self, member_id: UUID) -> Member | None:
        return None

    def update(self, member_id: UUID, mutate) -> Member:
        raise NotImplementedError


class FakeStoreInvitationRepository:
    """`StoreInvitationRepository` 의 구조적 구현 — 정본 4슬롯(C/R/R/U)이다.

    2026-08-02 전환 전에는 원자 셋(`issue`·`revoke`·`redeem`)이었다. 그 셋이 하던 조율은
    usecase 로 올라갔고(그쪽이 `UnitOfWork` 로 묶는다), 여기 남은 것은 저장 계약뿐이다.
    이 더블은 포트가 무엇을 요구하는지(시그니처)만 고정한다 — 조립(열린 초대 폐기 후
    발급 등)은 서비스·usecase 가 진다.

    ⚠️ **행동을 재는 대역은 여기가 아니다.** `update` 가 여기서 `NotImplementedError` 인
    것은 이 테스트가 Protocol 만족만 재기 때문이고, 콜백을 **실제로 먹이는** 대역은
    `tests/unit/test_redeem_store_invitation_usecase.py` 에 있다. 그쪽에서 인자만 리스트에
    담아 두면 엔티티의 전이 가드(`revoke` 의 멱등, `use` 의 `ensure_usable`)가 한 번도 안
    돌아 "대역이 검사기의 사정거리를 줄이는" 자리가 된다(이 레포에서 실제로 두 번 났다).
    """

    def create(self, invitation: StoreInvitation) -> StoreInvitation:
        return invitation

    def find_by(self, *, code_hash: str) -> StoreInvitation | None:
        return None

    def find_all(
        self,
        *,
        store_id: UUID,
        invite_role: StoreRole | Unset = UNSET,
        used_at: None | Unset = UNSET,
        revoked_at: None | Unset = UNSET,
    ) -> list[StoreInvitation]:
        return []

    def update(
        self,
        invitation_id: UUID,
        mutate: Callable[[StoreInvitation], None],
    ) -> StoreInvitation:
        raise NotImplementedError


class FakeAuthRepository:
    def find_active_membership_context_by_member_id(
        self,
        member_id: UUID,
    ) -> AuthMembershipContext | None:
        return None

    def find_active_membership_context_by_member_id_and_store_id(
        self,
        member_id: UUID,
        store_id: UUID,
    ) -> AuthMembershipContext | None:
        return None

    def ensure_dev_membership_context(self) -> AuthMembershipContext:
        raise NotImplementedError

    # 정본 슬롯은 엔티티(`RefreshToken`)를 주고받는다 — 읽기 모델 `AuthRefreshToken`
    # 이 아니다(포트 docstring "정본은 `RefreshToken` 엔티티다").
    # 2026-08-02: 원자 `issue`/`rotate` 가 C(`create`) + R(`find_all`) + U(`update`) 로 접혔다.
    def replace_active(self, member_id: UUID, token: RefreshToken, *, now: datetime) -> RefreshToken:
        return token

    def create(self, token: RefreshToken) -> RefreshToken:
        return token

    def find(self, token_id: UUID) -> RefreshToken | None:
        return None

    def find_all(
        self,
        *,
        member_id: UUID,
        revoked_at: None | Unset = UNSET,
    ) -> list[RefreshToken]:
        return []

    def update(self, token_id: UUID, mutate: Callable[[RefreshToken], None]) -> RefreshToken:
        raise NotImplementedError


class FakeSocialProviderVerifier:
    def verify(self, credential: SocialCredential) -> SocialAccount:
        return SocialAccount(
            provider=credential.provider,
            oauth_subject=credential.credential,
            email="member@example.com",
            display_name="Member",
            email_verified=True,
        )


class FakeTokenService:
    def issue_access_token(self, claims: AccessTokenClaims) -> str:
        return "access-token"

    def issue_refresh_token(self, claims: RefreshTokenClaims) -> str:
        return "refresh-token"

    def issue_join_store_token(self, claims: JoinStoreTokenClaims) -> str:
        return "join-store-token"

    def verify_access_token(self, token: str) -> AccessTokenClaims:
        return AccessTokenClaims(
            member_id=uuid4(),
            store_id=uuid4(),
            store_role="viewer",
            expires_at=datetime(2030, 6, 7, 12, 15, tzinfo=UTC),
        )

    def verify_refresh_token(self, token: str) -> RefreshTokenClaims:
        return RefreshTokenClaims(
            token_id=uuid4(),
            member_id=uuid4(),
            expires_at=datetime(2030, 8, 6, 12, 0, tzinfo=UTC),
        )

    def verify_join_store_token(self, token: str) -> JoinStoreTokenClaims:
        return JoinStoreTokenClaims(
            member_id=uuid4(),
            expires_at=datetime(2030, 6, 7, 12, 10, tzinfo=UTC),
        )


def test_auth_protocols_accept_structural_implementations():
    assert isinstance(FakeMemberRepository(), MemberRepository)
    assert isinstance(FakeStoreInvitationRepository(), StoreInvitationRepository)
    assert isinstance(FakeAuthRepository(), AuthRepository)
    # 정본(repositories)과 조회(queries)가 갈렸어도 같은 객체가 두 Protocol 을 모두 만족한다 —
    # 배선에서 같은 인스턴스를 두 번 넘길 수 있다는 사실을 여기서 고정한다.
    assert isinstance(FakeAuthRepository(), AuthQueries)
    assert isinstance(FakeSocialProviderVerifier(), SocialProviderVerifier)
    assert isinstance(FakeTokenService(), TokenIssuer)
    assert isinstance(FakeTokenService(), TokenVerifier)
