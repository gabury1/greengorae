"""auth usecase 단위 테스트.

FIXME(auth 계약 추종): 이 파일 26건 + test_auth_router.py 5건이 RED다. 렌즈 B(경계 정리)로
    usecase가 inbound Request DTO 대신 원시값을 받도록 계약을 바꿨는데 테스트와 가짜가
    안 따라왔다. 두 형태로 터진다 —
      TypeError: SocialLoginUsecase.execute() missing 2 required positional arguments
      TypeError: FakeSocialLoginUsecase.execute() got an unexpected keyword argument 'provider'
    뒤쪽이 렌즈 I가 경고한 "계약을 바꾸면 가짜도 따라가야 한다"의 실물이다(이번엔 다행히
    빨간불로 드러났다 — 가짜가 조용히 통과했으면 보증만 잃었을 것이다).
    지금 안 터지는 게 아니라 **이미 터져 있다.** 프로덕션 영향은 없지만(테스트만 RED)
    CI가 계속 실패하고, 다른 도메인 작업의 stash-diff 기준선을 오염시킨다.
    → auth 도메인 차례에 계약에 맞춰 테스트·가짜를 갱신할 것.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

import pytest

from app.common.error import AppException, AuthErrorCode
from app.core.application.auth import (
    CurrentSession,
    DevAuthTokenUsecase,
    GetCurrentSessionUsecase,
    LogoutUsecase,
    RefreshTokenUsecase,
    SocialLoginUsecase,
)
from app.core.application.member import JoinStoreUsecase
from app.core.ports.repositories.auth_repository import (
    AuthMember,
    AuthMembership,
    AuthMembershipContext,
    AuthRefreshToken,
    AuthStore,
)
from app.core.ports.external.auth_token import (
    AccessTokenClaims,
    JoinStoreTokenClaims,
    RefreshTokenClaims,
)
from app.core.ports.external.social_auth import SocialAccount, SocialCredential


NOW = datetime(2026, 6, 7, 12, 0, tzinfo=UTC)
MEMBER_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a67")
STORE_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a68")
MEMBERSHIP_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a69")
OLD_REFRESH_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a70")
NEW_REFRESH_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a71")


def request(**kwargs):
    return SimpleNamespace(**kwargs)


def member(*, status="active", withdrawn_at=None) -> AuthMember:
    return AuthMember(
        id=MEMBER_ID,
        email="member@example.com",
        name="Tempio Member",
        oauth_provider="kakao",
        status=status,
        withdrawn_at=withdrawn_at,
    )


def membership_context(
    *,
    store_status="ACTIVE",
    store_role="owner",
    membership_status="active",
    member_status="active",
    withdrawn_at=None,
) -> AuthMembershipContext:
    return AuthMembershipContext(
        member=member(status=member_status, withdrawn_at=withdrawn_at),
        store=AuthStore(
            id=STORE_ID,
            name="Tempio Store",
            address="Seoul",
            status=store_status,
        ),
        membership=AuthMembership(
            id=MEMBERSHIP_ID,
            member_id=MEMBER_ID,
            store_id=STORE_ID,
            store_role=store_role,
            status=membership_status,
        ),
    )


class FakeSocialVerifier:
    def __init__(self, *, email_verified: bool = False):
        self.calls = []
        self.email_verified = email_verified

    def verify(self, credential):
        self.calls.append(credential)
        return SocialAccount(
            provider=credential.provider,
            oauth_subject="oauth-subject-1",
            email="member@example.com",
            display_name="Tempio Member",
            email_verified=self.email_verified,
        )


class FakeTokenService:
    def __init__(self):
        self.access_claims: list[AccessTokenClaims] = []
        self.refresh_claims: list[RefreshTokenClaims] = []
        self.join_store_claims: list[JoinStoreTokenClaims] = []
        self.access_to_verify = AccessTokenClaims(
            MEMBER_ID,
            STORE_ID,
            "owner",
            NOW + timedelta(minutes=15),
        )
        self.refresh_to_verify = RefreshTokenClaims(
            OLD_REFRESH_ID,
            MEMBER_ID,
            NOW + timedelta(days=60),
        )
        self.join_store_to_verify = JoinStoreTokenClaims(MEMBER_ID, NOW + timedelta(minutes=10))

    def issue_access_token(self, claims: AccessTokenClaims) -> str:
        self.access_claims.append(claims)
        return f"access-{len(self.access_claims)}"

    def issue_refresh_token(self, claims: RefreshTokenClaims) -> str:
        self.refresh_claims.append(claims)
        return f"refresh-{len(self.refresh_claims)}"

    def issue_join_store_token(self, claims: JoinStoreTokenClaims) -> str:
        self.join_store_claims.append(claims)
        return f"join-{len(self.join_store_claims)}"

    def verify_access_token(self, token: str) -> AccessTokenClaims:
        if token != "access-token":
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)
        return self.access_to_verify

    def verify_refresh_token(self, token: str) -> RefreshTokenClaims:
        if token != "refresh-token":
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)
        return self.refresh_to_verify

    def verify_join_store_token(self, token: str) -> JoinStoreTokenClaims:
        if token != "join-store-token":
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)
        return self.join_store_to_verify


class FakeAuthRepository:
    def __init__(
        self,
        *,
        member_record=None,
        context=None,
        refresh_row=None,
        rotate_id=NEW_REFRESH_ID,
    ):
        self.member_record = member_record or member()
        self.context = context
        self.refresh_row = refresh_row
        self.rotate_id = rotate_id
        self.find_or_create_calls = []
        self.context_calls = []
        self.context_by_store_calls = []
        self.created_refresh_tokens = []
        self.join_calls = []
        self.find_refresh_calls = []
        self.rotate_calls = []
        self.revoke_calls = []
        self.ensure_dev_context_calls = 0

    def find_or_create_member_by_oauth(
        self,
        oauth_provider,
        oauth_subject,
        email_normalized,
        name,
        resolved_name,
        can_claim,
    ):
        self.find_or_create_calls.append(
            (oauth_provider, oauth_subject, email_normalized, name, resolved_name, can_claim)
        )
        return self.member_record

    def find_active_membership_context_by_member_id(self, member_id):
        self.context_calls.append(member_id)
        return self.context

    def find_active_membership_context_by_member_id_and_store_id(
        self,
        member_id,
        store_id,
    ):
        self.context_by_store_calls.append((member_id, store_id))
        return self.context

    def ensure_dev_membership_context(self):
        self.ensure_dev_context_calls += 1
        return self.context

    def use_invitation_to_create_membership(self, member_id, invite_code):
        self.join_calls.append((member_id, invite_code))
        return self.context

    def create_refresh_token(self, token_id, member_id, expires_at):
        row = AuthRefreshToken(token_id, member_id, expires_at, None)
        self.created_refresh_tokens.append(row)
        return row

    def find_refresh_token(self, token_id):
        self.find_refresh_calls.append(token_id)
        return self.refresh_row

    def rotate_refresh_token(
        self,
        current_token_id,
        next_token_id,
        member_id,
        expires_at,
    ):
        self.rotate_calls.append((current_token_id, next_token_id, member_id, expires_at))
        return AuthRefreshToken(next_token_id, member_id, expires_at, None)

    def revoke_refresh_token(self, token_id):
        self.revoke_calls.append(token_id)


def refresh_row(
    *,
    token_id=OLD_REFRESH_ID,
    member_id=MEMBER_ID,
    expires_at=None,
    revoked_at=None,
):
    return AuthRefreshToken(
        id=token_id,
        member_id=member_id,
        expires_at=expires_at or NOW + timedelta(days=60),
        revoked_at=revoked_at,
    )


def assert_error(exc_info, error_code):
    assert exc_info.value.error_code == error_code


def test_social_login_with_active_membership_issues_session_tokens_and_persists_refresh_row():
    verifier = FakeSocialVerifier()
    tokens = FakeTokenService()
    repo = FakeAuthRepository(context=membership_context())
    usecase = SocialLoginUsecase(repo, repo, verifier, tokens, clock=lambda: NOW)

    result = usecase.execute(
        request(
            provider="kakao",
            credential_type="access_token",
            credential="provider-token",
        )
    )

    assert verifier.calls == [
        SocialCredential(
            "kakao",
            "access_token",
            "provider-token",
            None,
            None,
        )
    ]
    assert repo.find_or_create_calls == [
        ("kakao", "oauth-subject-1", "member@example.com", "Tempio Member", "Tempio Member", False)
    ]
    assert repo.context_calls == [MEMBER_ID]
    assert result == {
        "member_id": str(MEMBER_ID),
        "store_id": str(STORE_ID),
        "store_role": "owner",
        "membership_status": "active",
        "requires_store_invite": False,
        "join_store_token": None,
        "access_token": "access-1",
        "refresh_token": "refresh-1",
    }
    assert tokens.access_claims == [
        AccessTokenClaims(MEMBER_ID, STORE_ID, "owner", NOW + timedelta(minutes=15))
    ]
    assert len(tokens.refresh_claims) == 1
    assert repo.created_refresh_tokens[0].id == tokens.refresh_claims[0].token_id
    assert repo.created_refresh_tokens[0].expires_at == NOW + timedelta(days=60)


def test_social_login_passes_provider_client_id_to_verifier_for_platform_specific_oauth():
    verifier = FakeSocialVerifier()
    usecase = SocialLoginUsecase(
        FakeAuthRepository(context=None),
        FakeAuthRepository(context=None),
        verifier,
        FakeTokenService(),
        clock=lambda: NOW,
    )

    usecase.execute(
        request(
            provider="apple",
            credential_type="authorization_code",
            credential="apple-code",
            raw_nonce="raw-nonce",
            provider_client_id="com.greengorae.store",
        )
    )

    assert verifier.calls == [
        SocialCredential(
            "apple",
            "authorization_code",
            "apple-code",
            "raw-nonce",
            "com.greengorae.store",
        )
    ]


def test_social_login_passes_verified_email_signal_to_repository_for_pending_claim():
    repo = FakeAuthRepository(context=membership_context())
    usecase = SocialLoginUsecase(
        repo,
        repo,
        FakeSocialVerifier(email_verified=True),
        FakeTokenService(),
        clock=lambda: NOW,
    )

    usecase.execute(
        request(
            provider="google",
            credential_type="id_token",
            credential="provider-token",
        )
    )

    assert repo.find_or_create_calls == [
        ("google", "oauth-subject-1", "member@example.com", "Tempio Member", "Tempio Member", True)
    ]


def test_social_login_uses_configured_token_ttls():
    tokens = FakeTokenService()
    repo = FakeAuthRepository(context=membership_context())
    usecase = SocialLoginUsecase(
        repo,
        repo,
        FakeSocialVerifier(),
        tokens,
        clock=lambda: NOW,
        access_token_ttl=timedelta(minutes=5),
        refresh_token_ttl=timedelta(days=7),
    )

    usecase.execute(
        request(
            provider="kakao",
            credential_type="access_token",
            credential="provider-token",
        )
    )

    assert tokens.access_claims[0].expires_at == NOW + timedelta(minutes=5)
    assert tokens.refresh_claims[0].expires_at == NOW + timedelta(days=7)


def test_social_login_without_membership_returns_join_store_token_only():
    tokens = FakeTokenService()
    repo = FakeAuthRepository(context=None)
    usecase = SocialLoginUsecase(
        repo,
        repo,
        FakeSocialVerifier(),
        tokens,
        clock=lambda: NOW,
    )

    result = usecase.execute(
        request(
            provider="kakao",
            credential_type="access_token",
            credential="provider-token",
        )
    )

    assert result == {
        "member_id": str(MEMBER_ID),
        "store_id": None,
        "store_role": None,
        "membership_status": "none",
        "requires_store_invite": True,
        "join_store_token": "join-1",
        "access_token": None,
        "refresh_token": None,
    }
    assert tokens.join_store_claims == [JoinStoreTokenClaims(MEMBER_ID, NOW + timedelta(minutes=10))]
    assert tokens.access_claims == []
    assert tokens.refresh_claims == []
    assert repo.created_refresh_tokens == []


def test_social_login_without_membership_uses_configured_join_store_token_ttl():
    tokens = FakeTokenService()
    repo = FakeAuthRepository(context=None)
    usecase = SocialLoginUsecase(
        repo,
        repo,
        FakeSocialVerifier(),
        tokens,
        clock=lambda: NOW,
        join_store_token_ttl=timedelta(minutes=3),
    )

    usecase.execute(
        request(
            provider="kakao",
            credential_type="access_token",
            credential="provider-token",
        )
    )

    assert tokens.join_store_claims == [JoinStoreTokenClaims(MEMBER_ID, NOW + timedelta(minutes=3))]


@pytest.mark.parametrize(
    "member_record",
    [
        member(status="suspended"),
        member(withdrawn_at=NOW),
    ],
)
def test_social_login_rejects_suspended_or_withdrawn_member(member_record):
    repo = FakeAuthRepository(member_record=member_record, context=None)
    usecase = SocialLoginUsecase(
        repo,
        repo,
        FakeSocialVerifier(),
        FakeTokenService(),
        clock=lambda: NOW,
    )

    with pytest.raises(AppException) as exc_info:
        usecase.execute(
            request(
                provider="kakao",
                credential_type="access_token",
                credential="provider-token",
            )
        )

    assert_error(exc_info, AuthErrorCode.AUTH_MEMBER_NOT_ALLOWED)


@pytest.mark.parametrize("store_status", ["INACTIVE", "ARCHIVED"])
def test_social_login_rejects_existing_membership_on_non_active_store(store_status):
    repo = FakeAuthRepository(context=membership_context(store_status=store_status))
    usecase = SocialLoginUsecase(
        repo,
        repo,
        FakeSocialVerifier(),
        FakeTokenService(),
        clock=lambda: NOW,
    )

    with pytest.raises(AppException) as exc_info:
        usecase.execute(
            request(
                provider="kakao",
                credential_type="access_token",
                credential="provider-token",
            )
        )

    assert_error(exc_info, AuthErrorCode.AUTH_STORE_NOT_ACTIVE)


def test_social_login_allows_existing_membership_on_onboarding_store():
    # 연결 키 발급 시점(ONBOARDING)에도 소셜 로그인 세션은 살아 있어야 한다.
    repo = FakeAuthRepository(context=membership_context(store_status="ONBOARDING"))
    usecase = SocialLoginUsecase(
        repo,
        repo,
        FakeSocialVerifier(),
        FakeTokenService(),
        clock=lambda: NOW,
    )

    result = usecase.execute(
        request(
            provider="kakao",
            credential_type="access_token",
            credential="provider-token",
        )
    )

    assert result["membership_status"] == "active"
    assert result["access_token"] == "access-1"
    assert result["refresh_token"] == "refresh-1"


def test_join_store_verifies_join_token_uses_invitation_transaction_and_issues_session():
    tokens = FakeTokenService()
    repo = FakeAuthRepository(context=membership_context())
    usecase = JoinStoreUsecase(repo, repo, tokens, clock=lambda: NOW)

    result = usecase.execute(request(join_store_token="join-store-token", invite_code="ABCD-1234"))

    assert repo.join_calls == [(MEMBER_ID, "ABCD-1234")]
    assert result == {
        "member_id": str(MEMBER_ID),
        "store_id": str(STORE_ID),
        "store_role": "owner",
        "membership_status": "active",
        "access_token": "access-1",
        "refresh_token": "refresh-1",
    }
    assert tokens.access_claims == [
        AccessTokenClaims(MEMBER_ID, STORE_ID, "owner", NOW + timedelta(minutes=15))
    ]
    assert repo.created_refresh_tokens[0].id == tokens.refresh_claims[0].token_id


@pytest.mark.parametrize("store_status", ["INACTIVE", "ARCHIVED"])
def test_join_store_rejects_non_active_store_after_transaction_result(store_status):
    repo = FakeAuthRepository(context=membership_context(store_status=store_status))
    usecase = JoinStoreUsecase(repo, repo, FakeTokenService(), clock=lambda: NOW)

    with pytest.raises(AppException) as exc_info:
        usecase.execute(request(join_store_token="join-store-token", invite_code="ABCD-1234"))

    assert_error(exc_info, AuthErrorCode.AUTH_STORE_NOT_ACTIVE)


def test_join_store_allows_onboarding_store_and_issues_session():
    # 연결 키는 ONBOARDING 매장에서 발급되므로, 소비 직후 세션 발급까지 통과해야 한다.
    repo = FakeAuthRepository(context=membership_context(store_status="ONBOARDING"))
    usecase = JoinStoreUsecase(repo, repo, FakeTokenService(), clock=lambda: NOW)

    result = usecase.execute(request(join_store_token="join-store-token", invite_code="ABCD-1234"))

    assert result["membership_status"] == "active"
    assert result["access_token"] == "access-1"
    assert result["refresh_token"] == "refresh-1"


def test_join_store_staff_invite_on_onboarding_store_creates_active_staff_membership():
    # 제품 결정: 소비 완화는 owner뿐 아니라 staff/manager/viewer 초대에도 적용된다.
    tokens = FakeTokenService()
    tokens.access_to_verify = AccessTokenClaims(
        MEMBER_ID,
        STORE_ID,
        "staff",
        NOW + timedelta(minutes=15),
    )
    repo = FakeAuthRepository(context=membership_context(store_status="ONBOARDING", store_role="staff"))
    usecase = JoinStoreUsecase(repo, repo, tokens, clock=lambda: NOW)

    result = usecase.execute(request(join_store_token="join-store-token", invite_code="ABCD-1234"))

    assert result["store_role"] == "staff"
    assert result["membership_status"] == "active"
    assert result["access_token"] == "access-1"


def test_dev_auth_token_disabled_rejects_token_issuance():
    repo = FakeAuthRepository(context=membership_context())
    usecase = DevAuthTokenUsecase(
        repo,
        FakeTokenService(),
        enabled=False,
        clock=lambda: NOW,
    )

    with pytest.raises(AppException) as exc_info:
        usecase.execute(request(member_id=MEMBER_ID, store_id=STORE_ID))

    assert_error(exc_info, AuthErrorCode.AUTH_DEV_TOKEN_DISABLED)
    assert repo.context_by_store_calls == []


def test_dev_auth_token_issues_session_for_existing_active_membership():
    tokens = FakeTokenService()
    repo = FakeAuthRepository(context=membership_context())
    usecase = DevAuthTokenUsecase(
        repo,
        tokens,
        enabled=True,
        clock=lambda: NOW,
        token_id_factory=lambda: NEW_REFRESH_ID,
    )

    result = usecase.execute(request(member_id=MEMBER_ID, store_id=STORE_ID))

    assert repo.context_by_store_calls == [(MEMBER_ID, STORE_ID)]
    assert result == {
        "member_id": str(MEMBER_ID),
        "store_id": str(STORE_ID),
        "store_role": "owner",
        "membership_status": "active",
        "access_token": "access-1",
        "refresh_token": "refresh-1",
    }
    assert tokens.access_claims == [
        AccessTokenClaims(MEMBER_ID, STORE_ID, "owner", NOW + timedelta(minutes=15))
    ]
    assert tokens.refresh_claims == [
        RefreshTokenClaims(
            NEW_REFRESH_ID,
            MEMBER_ID,
            NOW + timedelta(days=60),
        )
    ]
    assert repo.created_refresh_tokens[0].id == NEW_REFRESH_ID


def test_dev_auth_token_without_ids_creates_or_reuses_dev_membership_context():
    tokens = FakeTokenService()
    repo = FakeAuthRepository(context=membership_context())
    usecase = DevAuthTokenUsecase(repo, tokens, enabled=True, clock=lambda: NOW)

    result = usecase.execute(request(member_id=None, store_id=None))

    assert repo.ensure_dev_context_calls == 1
    assert repo.context_by_store_calls == []
    assert result["access_token"] == "access-1"
    assert result["refresh_token"] == "refresh-1"


def test_refresh_revalidates_refresh_row_context_and_rotates_refresh_token():
    tokens = FakeTokenService()
    repo = FakeAuthRepository(context=membership_context(), refresh_row=refresh_row())
    usecase = RefreshTokenUsecase(
        repo,
        tokens,
        clock=lambda: NOW,
        token_id_factory=lambda: NEW_REFRESH_ID,
    )

    result = usecase.execute(request(refresh_token="refresh-token"))

    assert repo.find_refresh_calls == [OLD_REFRESH_ID]
    assert repo.context_calls == [MEMBER_ID]
    assert repo.rotate_calls == [(OLD_REFRESH_ID, NEW_REFRESH_ID, MEMBER_ID, NOW + timedelta(days=60))]
    assert result == {"access_token": "access-1", "refresh_token": "refresh-1"}
    assert tokens.access_claims == [
        AccessTokenClaims(MEMBER_ID, STORE_ID, "owner", NOW + timedelta(minutes=15))
    ]
    assert tokens.refresh_claims == [
        RefreshTokenClaims(
            NEW_REFRESH_ID,
            MEMBER_ID,
            NOW + timedelta(days=60),
        )
    ]


def test_refresh_uses_configured_token_ttls():
    tokens = FakeTokenService()
    repo = FakeAuthRepository(context=membership_context(), refresh_row=refresh_row())
    usecase = RefreshTokenUsecase(
        repo,
        tokens,
        clock=lambda: NOW,
        token_id_factory=lambda: NEW_REFRESH_ID,
        access_token_ttl=timedelta(minutes=4),
        refresh_token_ttl=timedelta(days=9),
    )

    usecase.execute(request(refresh_token="refresh-token"))

    assert tokens.access_claims[0].expires_at == NOW + timedelta(minutes=4)
    assert tokens.refresh_claims[0].expires_at == NOW + timedelta(days=9)


@pytest.mark.parametrize(
    ("row", "expected_error"),
    [
        (None, AuthErrorCode.AUTH_TOKEN_INVALID),
        (refresh_row(revoked_at=NOW), AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED),
        (refresh_row(expires_at=NOW - timedelta(seconds=1)), AuthErrorCode.AUTH_TOKEN_EXPIRED),
        (
            refresh_row(member_id=UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a99")),
            AuthErrorCode.AUTH_TOKEN_INVALID,
        ),
    ],
)
def test_refresh_rejects_unknown_revoked_expired_or_member_mismatched_refresh_row(row, expected_error):
    repo = FakeAuthRepository(context=membership_context(), refresh_row=row)
    usecase = RefreshTokenUsecase(repo, FakeTokenService(), clock=lambda: NOW)

    with pytest.raises(AppException) as exc_info:
        usecase.execute(request(refresh_token="refresh-token"))

    assert_error(exc_info, expected_error)


@pytest.mark.parametrize("store_status", ["INACTIVE", "ARCHIVED"])
def test_refresh_rejects_context_on_non_active_store(store_status):
    repo = FakeAuthRepository(
        context=membership_context(store_status=store_status), refresh_row=refresh_row()
    )
    usecase = RefreshTokenUsecase(repo, FakeTokenService(), clock=lambda: NOW)

    with pytest.raises(AppException) as exc_info:
        usecase.execute(request(refresh_token="refresh-token"))

    assert_error(exc_info, AuthErrorCode.AUTH_STORE_NOT_ACTIVE)


def test_refresh_allows_context_on_onboarding_store():
    repo = FakeAuthRepository(
        context=membership_context(store_status="ONBOARDING"), refresh_row=refresh_row()
    )
    usecase = RefreshTokenUsecase(
        repo,
        FakeTokenService(),
        clock=lambda: NOW,
        token_id_factory=lambda: NEW_REFRESH_ID,
    )

    result = usecase.execute(request(refresh_token="refresh-token"))

    assert result == {"access_token": "access-1", "refresh_token": "refresh-1"}


def test_logout_revokes_refresh_token_and_treats_already_revoked_row_as_success():
    active_repo = FakeAuthRepository(refresh_row=refresh_row())
    active_usecase = LogoutUsecase(active_repo, FakeTokenService(), clock=lambda: NOW)

    active_result = active_usecase.execute(request(refresh_token="refresh-token"))

    revoked_repo = FakeAuthRepository(refresh_row=refresh_row(revoked_at=NOW))
    revoked_usecase = LogoutUsecase(revoked_repo, FakeTokenService(), clock=lambda: NOW)
    revoked_result = revoked_usecase.execute(request(refresh_token="refresh-token"))

    assert active_result == {"logged_out": True}
    assert active_repo.revoke_calls == [OLD_REFRESH_ID]
    assert revoked_result == {"logged_out": True}
    assert revoked_repo.revoke_calls == []


def test_logout_rejects_unknown_or_expired_refresh_token_rows():
    repo = FakeAuthRepository(refresh_row=None)
    usecase = LogoutUsecase(repo, FakeTokenService(), clock=lambda: NOW)

    with pytest.raises(AppException) as exc_info:
        usecase.execute(request(refresh_token="refresh-token"))

    assert_error(exc_info, AuthErrorCode.AUTH_TOKEN_INVALID)


def test_get_current_session_verifies_access_token_revalidates_db_and_returns_session_with_auth_me_data():
    repo = FakeAuthRepository(context=membership_context())
    usecase = GetCurrentSessionUsecase(repo, FakeTokenService())

    result = usecase.execute("access-token")

    assert repo.context_calls == []
    assert repo.context_by_store_calls == [(MEMBER_ID, STORE_ID)]
    assert isinstance(result, CurrentSession)
    assert result.member_id == str(MEMBER_ID)
    assert result.store_id == str(STORE_ID)
    assert result.store_role == "owner"
    assert result.auth_me_data == {
        "member": {
            "id": str(MEMBER_ID),
            "email": "member@example.com",
            "display_name": "Tempio Member",
            "provider": "kakao",
        },
        "store": {
            "id": str(STORE_ID),
            "name": "Tempio Store",
            "address": "Seoul",
        },
        "membership": {
            "role": "owner",
            "status": "active",
        },
    }


@pytest.mark.parametrize(
    "claims",
    [
        AccessTokenClaims(
            MEMBER_ID,
            UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a99"),
            "owner",
            NOW + timedelta(minutes=15),
        ),
        AccessTokenClaims(MEMBER_ID, STORE_ID, "staff", NOW + timedelta(minutes=15)),
    ],
)
def test_get_current_session_rejects_access_token_context_mismatch(claims):
    tokens = FakeTokenService()
    tokens.access_to_verify = claims
    usecase = GetCurrentSessionUsecase(FakeAuthRepository(context=membership_context()), tokens)

    with pytest.raises(AppException) as exc_info:
        usecase.execute("access-token")

    assert_error(exc_info, AuthErrorCode.AUTH_TOKEN_INVALID)


def test_get_current_session_rejects_invalid_token_and_non_active_store():
    usecase = GetCurrentSessionUsecase(
        FakeAuthRepository(context=membership_context(store_status="INACTIVE")),
        FakeTokenService(),
    )

    with pytest.raises(AppException) as invalid_header:
        usecase.execute("invalid-token")
    with pytest.raises(AppException) as inactive_store:
        usecase.execute("access-token")

    assert_error(invalid_header, AuthErrorCode.AUTH_TOKEN_INVALID)
    assert_error(inactive_store, AuthErrorCode.AUTH_STORE_NOT_ACTIVE)


def test_get_current_session_allows_onboarding_store():
    # 온보딩 중 매장에 연결된 세션도 /auth/me·모바일 요청이 계속 동작해야 한다.
    usecase = GetCurrentSessionUsecase(
        FakeAuthRepository(context=membership_context(store_status="ONBOARDING")),
        FakeTokenService(),
    )

    result = usecase.execute("access-token")

    assert isinstance(result, CurrentSession)
    assert result.store_id == str(STORE_ID)


@pytest.mark.parametrize("store_status", ["INACTIVE", "ARCHIVED"])
def test_get_current_session_can_skip_store_status_gate_for_settings(store_status):
    usecase = GetCurrentSessionUsecase(
        FakeAuthRepository(context=membership_context(store_status=store_status)),
        FakeTokenService(),
    )

    result = usecase.execute("access-token", allow_inactive_store=True)

    assert isinstance(result, CurrentSession)
    assert result.store_id == str(STORE_ID)


def test_get_current_session_rejects_when_member_has_no_membership_for_store():
    """매장 격리: 토큰의 (member, store)로 활성 멤버십을 못 찾으면 세션 거부.

    다른 매장을 가리키는 토큰(=그 매장 멤버가 아님)은 여기서 막힌다. 실 SQL 격리는
    tests/integration/test_mobile_store_isolation_db.py 에서 2매장으로 검증.
    """
    usecase = GetCurrentSessionUsecase(FakeAuthRepository(context=None), FakeTokenService())

    with pytest.raises(AppException) as exc_info:
        usecase.execute("access-token")

    assert_error(exc_info, AuthErrorCode.AUTH_MEMBERSHIP_NOT_FOUND)


def test_get_current_session_rejects_archived_membership_context():
    usecase = GetCurrentSessionUsecase(
        FakeAuthRepository(context=membership_context(membership_status="archived")),
        FakeTokenService(),
    )

    with pytest.raises(AppException) as exc_info:
        usecase.execute("access-token")

    assert_error(exc_info, AuthErrorCode.AUTH_MEMBERSHIP_NOT_FOUND)
