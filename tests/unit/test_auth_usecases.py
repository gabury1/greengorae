"""auth usecase 단위 테스트.

usecase 는 inbound Request DTO 를 모르고 원시값만 받는다(렌즈 B: 경계 정리).
따라서 여기서도 라우터와 똑같이 원시값을 풀어서 넘긴다 —
usecase.execute(provider="kakao", ...) 처럼. DTO 흉내(SimpleNamespace)를 끼워 넣지 말 것:
그렇게 하면 실제 시그니처와 어긋나도 가짜가 조용히 통과해 보증을 잃는다.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from contextlib import nullcontext

from app.common.error import AppException, AuthErrorCode
from app.core.application.auth import (
    MobileSession,
    DevAuthTokenUsecase,
    ResolveMobileSessionUsecase,
    LogoutUsecase,
    RefreshTokenUsecase,
    SocialLoginUsecase,
)
from app.core.application.auth import JoinStoreUsecase
from app.core.application.auth.helpers.token_audit import token_id_hash
from app.core.application.membership.redeem_store_invitation_usecase import (
    StoreInvitationRedeemedResult,
)
from app.core.domain.models.auth.refresh_token import RefreshToken
from app.core.domain.services.auth.session_token_service import SessionTokenService
from app.core.domain.models.member.enums.membership_status import MembershipStatus
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.store.enums.store_status import StoreStatus
from app.core.ports.contracts.session import SessionContextView, SessionMemberView, SessionStoreView

from app.core.ports.external.auth_token import (
    AccessTokenClaims,
    JoinStoreTokenClaims,
    RefreshTokenClaims,
)
from app.core.ports.contracts.session import SessionIssued, StoreJoinRequired
from app.core.domain.models.member.member import Member, OauthProvider
from app.core.domain.models.member.membership import Membership
from app.core.ports.external.social_auth import SocialAccount, SocialCredential
from app.core.ports.repositories.store_scope import UNSET


NOW = datetime(2026, 6, 7, 12, 0, tzinfo=UTC)
MEMBER_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a67")
STORE_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a68")
MEMBERSHIP_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a69")
OLD_REFRESH_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a70")
NEW_REFRESH_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a71")


def member(*, status="active", withdrawn_at=None) -> SessionMemberView:
    """멤버십 컨텍스트가 싣고 다니는 회원 — 조인 결과의 읽기 투영이다."""
    return SessionMemberView(
        id=MEMBER_ID,
        email="member@example.com",
        name="Tempio Member",
        oauth_provider="kakao",
        status=status,
        withdrawn_at=withdrawn_at,
    )


def member_entity(*, status="active", withdrawn_at=None) -> Member:
    """원자 `claim` 이 돌려주는 회원 — 투영이 아니라 엔티티다.

    같은 회원인데 두 형태인 이유는 경로가 달라서다. 소셜 로그인은 회원 한 명을 통째로
    다루므로 엔티티가 오가고, 세션 환원은 회원·멤버십·매장을 조인해 필요한 값만 싣는다.
    """
    return Member(
        id=MEMBER_ID,
        email="member@example.com",
        name="Tempio Member",
        oauth_provider="kakao",
        oauth_subject="oauth-subject-1",
        status=status,
        withdrawn_at=withdrawn_at,
        created_at=NOW,
        updated_at=NOW,
    )


def membership_context(
    *,
    store_status="ACTIVE",
    store_role="owner",
    membership_status="active",
    member_status="active",
    withdrawn_at=None,
) -> SessionContextView:
    return SessionContextView(
        member=member(status=member_status, withdrawn_at=withdrawn_at),
        # 어휘로 좁혀 담는다 — 실물 어댑터도 경계에서 그렇게 한다(2026-08-04).
        # 원시 문자열을 담으면 타입은 enum 이라 말하는데 `str` 이 들어앉아, 정체성 비교
        # (`is`)가 조용히 거짓이 된다.
        store=SessionStoreView(
            id=STORE_ID,
            name="Tempio Store",
            address="Seoul",
            status=StoreStatus(store_status),
        ),
        membership=Membership(
            id=MEMBERSHIP_ID,
            member_id=MEMBER_ID,
            store_id=STORE_ID,
            store_role=StoreRole(store_role),
            status=MembershipStatus(membership_status),
            created_at=NOW,
            updated_at=NOW,
        ),
    )


def redeemed_result(**kwargs) -> StoreInvitationRedeemedResult:
    """초대 소비가 돌려주는 결과 — 같은 값의 **소비 쪽 모양**이다.

    위 컨텍스트에서 값을 끌어와 세운다. 두 모양이 갈라진 것은 2026-08-06 이고, 소유가 다르다
    — 소비 유스케이스는 자기 결과를 내고, 세션 입력(`SessionContextView`)은 `JoinStoreUsecase`
    가 옮겨 담는다. 여기서 그 값을 다시 손으로 적으면 둘이 조용히 어긋난다.
    """
    context = membership_context(**kwargs)
    return StoreInvitationRedeemedResult(
        member_id=context.member.id,
        member_email=context.member.email,
        member_name=context.member.name,
        member_oauth_provider=context.member.oauth_provider,
        member_status=context.member.status,
        member_withdrawn_at=context.member.withdrawn_at,
        store_id=context.store.id,
        store_name=context.store.name,
        store_address=context.store.address,
        store_status=context.store.status,
        membership=context.membership,
    )


def session_token_service(repo, token_issuer=None, **policy):
    """발급 서비스 대역 조립 — TTL·id 팩토리는 이제 **이 서비스**의 정책이다.

    2026-08-05 전에는 유스케이스 생성자가 그것들을 받아 도메인 함수로 흘려보냈다.
    테스트가 정책을 고정하려면 그 서비스를 만들면 된다.
    """
    return SessionTokenService(repo, token_issuer or FakeTokenService(), **policy)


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


class FakeUnitOfWork:
    """`UnitOfWork` 포트의 대역.

    ⚠️ **대역이 검사기의 사정거리를 줄이지 않게** 실물의 계약을 그대로 흉내 낸다:
      · 중첩을 `RuntimeError` 로 거절한다(실물은 `ContextVar` 로 그렇게 한다).
      · 예외를 삼키지 않는다(`__exit__` 이 falsy 를 돌려준다).
    그리고 `open` 을 노출해서, 저장소 호출이 **블록 안에서** 일어났는지를 테스트가 잴 수
    있게 한다 — "uow 를 열었다"만 재면 폐기와 INSERT 가 블록 밖으로 새 나가도 초록이다.
    """

    def __init__(self):
        self.open = False
        self.commits = 0
        self.rollbacks = 0

    def __enter__(self):
        if self.open:
            raise RuntimeError("UnitOfWork 가 이미 열려 있다 — 중첩은 허용하지 않는다")
        self.open = True
        return self

    def __exit__(self, exc_type, exc, tb):
        self.open = False
        if exc_type is None:
            self.commits += 1
        else:
            self.rollbacks += 1
        return None


class FakeAuthPorts:
    def __init__(
        self,
        *,
        member_record=None,
        context=None,
        refresh_row=None,
        stored_rows=(),
    ):
        self.member_record = member_record or member_entity()
        self.context = context
        self.refresh_row = refresh_row
        # 저장된 행들 — `find_all` 의 필터와 `update` 의 복원이 여기서 읽는다.
        # `refresh_row` 는 `find` 가 돌려주는 행이자 기본 저장 행이다.
        self.rows = {row.id: row for row in stored_rows}
        if refresh_row is not None:
            self.rows.setdefault(refresh_row.id, refresh_row)
        self.uow = FakeUnitOfWork()
        self.replace_active_calls = []
        self.rotate_active_calls = []
        self.claim_calls = []
        self.context_calls = []
        self.context_by_store_calls = []
        self.created_refresh_tokens = []
        self.create_in_transaction = []
        # 2026-08-02: `redeem_calls` 는 걷혔다. 초대 소비는 더 이상 이 저장소의 원자가
        # 아니라 `RedeemStoreInvitationUsecase` 의 트랜잭션이라, 그 기록은 아래
        # `FakeRedeemStoreInvitationUsecase.calls` 로 옮겨졌다.
        self.find_refresh_calls = []
        self.find_all_calls = []
        self.revoke_calls = []
        self.update_in_transaction = []
        self.ensure_dev_context_calls = 0

    # `MemberRepository` 의 원자 슬롯. 2026-08-01 에 `find_or_create_member_by_oauth`
    # 에서 개명됐다(원자 이름 사전: 자연키 get-or-create = `claim`).
    def claim(self, member):
        self.claim_calls.append(member)
        return self.member_record

    def find_first_store_session_context(self, member_id):
        self.context_calls.append(member_id)
        return self.context

    def find_session_context(
        self,
        member_id,
        store_id,
    ):
        self.context_by_store_calls.append((member_id, store_id))
        return self.context

    def ensure_dev_membership_context(self):
        self.ensure_dev_context_calls += 1
        return self.context

    # 정본 슬롯은 엔티티(`RefreshToken`)를 주고받는다 — 읽기 모델 `AuthRefreshToken`
    # 이 아니다. 그래서 발급 기록도 엔티티 그대로 담는다.
    def create(self, token):
        self.created_refresh_tokens.append(token)
        self.create_in_transaction.append(self.uow.open)
        self.rows[token.id] = token
        return token

    def replace_active(self, member_id, token, *, now):
        """활성 토큰 갈아 끼우기 — 실물처럼 폐기와 삽입을 한 덩어리로 흉내 낸다.

        `create`/`update` 를 그대로 태우므로 `*_in_transaction` 기록도 실물과 같은 모양이
        남는다. 실물은 `write_tx` 가 주변 트랜잭션에 합류하는데, 여기서는 그 합류 여부를
        `self.uow.open` 값이 대신 말한다.
        """
        self.replace_active_calls.append((member_id, token.id))
        # 실물 `write_tx` 와 같은 모양 — 주변 트랜잭션이 있으면 합류하고 없으면 자기가 연다.
        # 더블이 항상 열면 "합류해야 할 자리에서 중첩"이 안 걸리고, 항상 안 열면
        # "경계 밖에서 두 문장이 갈렸다"가 안 걸린다.
        boundary = nullcontext() if self.uow.open else self.uow
        with boundary:
            for prior in self.find_all(member_id=member_id, revoked_at=None):
                self.update(prior.id, lambda entity: entity.revoke(now=now))
            return self.create(token)

    def rotate_active(self, old_token_id, token, *, now):
        """회전 — 짝인 `replace_active` 와 **전이가 다르다**(`revoke_for_rotation`).

        여기서 콜백을 실제로 태우는 것이 요점이다. 이미 폐기된 행이면 그 전이가 던지고,
        그 예외가 `create` 앞에서 나므로 **새 토큰이 안 남는다** — 그게 재사용 거절의 값이고,
        더블이 전이를 안 태우면 그 사실을 잴 방법이 없다.
        """
        self.rotate_active_calls.append((old_token_id, token.id))
        boundary = nullcontext() if self.uow.open else self.uow
        with boundary:
            self.update(old_token_id, lambda entity: entity.revoke_for_rotation(now=now))
            return self.create(token)

    def find(self, token_id):
        self.find_refresh_calls.append(token_id)
        return self.refresh_row

    def find_all(self, *, member_id, revoked_at=UNSET):
        # 필터를 **실제로** 건다 — 인자만 담아 두면 발급 경로가 술어를 잘못 줘도 초록이다.
        self.find_all_calls.append((member_id, revoked_at))
        rows = [row for row in self.rows.values() if row.member_id == member_id]
        if revoked_at is None:
            rows = [row for row in rows if row.revoked_at is None]
        return [row.model_copy(deep=True) for row in rows]

    def update(self, token_id, mutate):
        # U 는 잠근 행을 엔티티로 복원해 콜백을 먹인다 — 가짜도 같은 모양을 흉내 낸다.
        # 콜백이 실제로 엔티티를 바꾸는지(`revoke` / `revoke_for_rotation`)를 여기서 볼 수
        # 있어야 "불렀다"가 아니라 "무엇을 했다"를 잴 수 있고, 콜백이 던지는 도메인 예외도
        # 실물처럼 그대로 올라간다.
        stored = self.rows.get(token_id)
        if stored is None:
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)
        entity = stored.model_copy(deep=True)
        mutate(entity)
        self.rows[token_id] = entity
        self.revoke_calls.append((token_id, entity.revoked_at))
        self.update_in_transaction.append(self.uow.open)
        return entity


def refresh_row(
    *,
    token_id=OLD_REFRESH_ID,
    member_id=MEMBER_ID,
    expires_at=None,
    revoked_at=None,
):
    return RefreshToken(
        id=token_id,
        member_id=member_id,
        expires_at=expires_at or NOW + timedelta(days=60),
        revoked_at=revoked_at,
        created_at=NOW - timedelta(days=1),
    )


def assert_error(exc_info, error_code):
    assert exc_info.value.error_code == error_code


def test_social_login_with_active_membership_issues_session_tokens_and_persists_refresh_row():
    verifier = FakeSocialVerifier()
    tokens = FakeTokenService()
    repo = FakeAuthPorts(context=membership_context())
    usecase = SocialLoginUsecase(repo, repo, verifier, session_token_service(repo, tokens), clock=lambda: NOW)

    result = usecase.execute(provider="kakao", credential_type="access_token", credential="provider-token")

    assert verifier.calls == [
        SocialCredential(
            "kakao",
            "access_token",
            "provider-token",
            None,
            None,
        )
    ]
    # 저장소에는 판정이 끝난 엔티티가 건너간다 — 원시값을 미리 계산해 넘기지 않는다.
    (registered,) = repo.claim_calls
    assert registered.oauth_provider is OauthProvider.KAKAO
    assert registered.oauth_subject == "oauth-subject-1"
    assert registered.email.value == "member@example.com"
    assert registered.name == "Tempio Member"
    assert registered.created_at == NOW
    assert repo.context_calls == [MEMBER_ID]
    assert result == SessionIssued(
        member_id=MEMBER_ID,
        store_id=STORE_ID,
        store_role="owner",
        membership_status="active",
        access_token="access-1",
        refresh_token="refresh-1",
    )
    assert tokens.access_claims == [
        AccessTokenClaims(MEMBER_ID, STORE_ID, "owner", NOW + timedelta(minutes=15))
    ]
    assert len(tokens.refresh_claims) == 1
    assert repo.created_refresh_tokens[0].id == tokens.refresh_claims[0].token_id
    assert repo.created_refresh_tokens[0].expires_at == NOW + timedelta(days=60)


def test_social_login_passes_provider_client_id_to_verifier_for_platform_specific_oauth():
    verifier = FakeSocialVerifier()
    repo = FakeAuthPorts(context=None)
    usecase = SocialLoginUsecase(
        repo,
        repo,
        verifier,
        session_token_service(repo, FakeTokenService()),
        clock=lambda: NOW,
    )

    usecase.execute(
        provider="apple",
        credential_type="authorization_code",
        credential="apple-code",
        raw_nonce="raw-nonce",
        provider_client_id="com.greengorae.store",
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


def test_social_login_uses_configured_token_ttls():
    tokens = FakeTokenService()
    repo = FakeAuthPorts(context=membership_context())
    usecase = SocialLoginUsecase(
        repo,
        repo,
        FakeSocialVerifier(),
        session_token_service(
            repo, tokens, access_token_ttl=timedelta(minutes=5), refresh_token_ttl=timedelta(days=7)
        ),
        clock=lambda: NOW,
    )

    usecase.execute(provider="kakao", credential_type="access_token", credential="provider-token")

    assert tokens.access_claims[0].expires_at == NOW + timedelta(minutes=5)
    assert tokens.refresh_claims[0].expires_at == NOW + timedelta(days=7)


def test_social_login_without_membership_returns_join_store_token_only():
    tokens = FakeTokenService()
    repo = FakeAuthPorts(context=None)
    usecase = SocialLoginUsecase(
        repo,
        repo,
        FakeSocialVerifier(),
        session_token_service(repo, tokens),
        clock=lambda: NOW,
    )

    result = usecase.execute(provider="kakao", credential_type="access_token", credential="provider-token")

    # 매장 소속이 없으면 세션이 아니라 가입 토큰 — 타입이 그 사실을 담는다.
    # 전에는 두 결과가 같은 dict 를 공유해 `membership_status="none"` 을 지어내야 했다.
    assert result == StoreJoinRequired(member_id=MEMBER_ID, join_store_token="join-1")
    assert tokens.join_store_claims == [JoinStoreTokenClaims(MEMBER_ID, NOW + timedelta(minutes=10))]
    assert tokens.access_claims == []
    assert tokens.refresh_claims == []
    assert repo.created_refresh_tokens == []


def test_social_login_without_membership_uses_configured_join_store_token_ttl():
    tokens = FakeTokenService()
    repo = FakeAuthPorts(context=None)
    usecase = SocialLoginUsecase(
        repo,
        repo,
        FakeSocialVerifier(),
        session_token_service(repo, tokens, join_store_token_ttl=timedelta(minutes=3)),
        clock=lambda: NOW,
    )

    usecase.execute(provider="kakao", credential_type="access_token", credential="provider-token")

    assert tokens.join_store_claims == [JoinStoreTokenClaims(MEMBER_ID, NOW + timedelta(minutes=3))]


@pytest.mark.parametrize(
    "member_record",
    [
        member_entity(status="suspended"),
        member_entity(withdrawn_at=NOW),
    ],
)
def test_social_login_rejects_suspended_or_withdrawn_member(member_record):
    repo = FakeAuthPorts(member_record=member_record, context=None)
    usecase = SocialLoginUsecase(
        repo,
        repo,
        FakeSocialVerifier(),
        session_token_service(repo, FakeTokenService()),
        clock=lambda: NOW,
    )

    with pytest.raises(AppException) as exc_info:
        usecase.execute(provider="kakao", credential_type="access_token", credential="provider-token")

    assert_error(exc_info, AuthErrorCode.MEMBER_NOT_ALLOWED)


@pytest.mark.parametrize("store_status", ["INACTIVE", "ARCHIVED"])
def test_social_login_rejects_existing_membership_on_non_active_store(store_status):
    repo = FakeAuthPorts(context=membership_context(store_status=store_status))
    usecase = SocialLoginUsecase(
        repo,
        repo,
        FakeSocialVerifier(),
        session_token_service(repo, FakeTokenService()),
        clock=lambda: NOW,
    )

    with pytest.raises(AppException) as exc_info:
        usecase.execute(provider="kakao", credential_type="access_token", credential="provider-token")

    assert_error(exc_info, AuthErrorCode.STORE_NOT_ACTIVE)


def test_social_login_allows_existing_membership_on_onboarding_store():
    # 연결 키 발급 시점(ONBOARDING)에도 소셜 로그인 세션은 살아 있어야 한다.
    repo = FakeAuthPorts(context=membership_context(store_status="ONBOARDING"))
    usecase = SocialLoginUsecase(
        repo,
        repo,
        FakeSocialVerifier(),
        session_token_service(repo, FakeTokenService()),
        clock=lambda: NOW,
    )

    result = usecase.execute(provider="kakao", credential_type="access_token", credential="provider-token")

    assert result.membership_status == "active"
    assert result.access_token == "access-1"
    assert result.refresh_token == "refresh-1"


# ---------------------------------------------------------------------------
# 발급 경로의 선행 토큰 걷기 — 옛 원자 `RefreshTokenRepository.issue` 가 갈린 자리
# ---------------------------------------------------------------------------
#
# 구 `issue` 는 "선행 활성 토큰 일괄 폐기 UPDATE + INSERT" 를 한 저장소 메서드에 묶고
# 있었다. 그 묶음이 `UnitOfWork` + `find_all`(활성 필터) + `update`(엔티티 전이) + `create`
# 로 갈렸으므로, 그 조립이 실제로 맞는지를 **usecase 레벨**에서 재야 한다.
# 아래 셋이 각각 다른 실패를 잡는다: 술어(누구 것을 걷나) · 경계(한 트랜잭션인가) ·
# 멱등(이미 폐기된 것을 다시 안 건드리나).


def test_social_login_revokes_the_prior_active_token_inside_one_transaction():
    """ "회원당 활성 토큰 1개" 를 지키는 조립 — 폐기와 새 행이 같은 블록 안이어야 한다.

    블록이 갈리면 실 DB 에서 둘 중 하나가 난다: 폐기만 커밋돼 세션이 사라지거나,
    활성 토큰이 둘이 되려다 `uq_refresh_tokens_active_member` 에서 터진다.
    """
    prior = refresh_row()
    repo = FakeAuthPorts(context=membership_context(), stored_rows=(prior,))
    usecase = SocialLoginUsecase(
        repo,
        repo,
        FakeSocialVerifier(),
        session_token_service(repo, FakeTokenService(), token_id_factory=lambda: NEW_REFRESH_ID),
        clock=lambda: NOW,
    )

    usecase.execute(provider="kakao", credential_type="access_token", credential="provider-token")

    # 걷을 대상을 고르는 술어가 부분 유니크의 `WHERE revoked_at is null` 과 같은 자리다.
    assert repo.find_all_calls == [(MEMBER_ID, None)]
    # "불렀다"가 아니라 "무엇을 했다" — 콜백이 엔티티에 폐기 시각을 박았는가.
    assert repo.revoke_calls == [(OLD_REFRESH_ID, NOW)]
    assert repo.rows[OLD_REFRESH_ID].revoked_at == NOW
    assert repo.update_in_transaction == [True], "선행 폐기가 트랜잭션 밖에서 일어났다"
    assert repo.create_in_transaction == [True], "새 행 INSERT 가 트랜잭션 밖에서 일어났다"
    assert (repo.uow.commits, repo.uow.rollbacks) == (1, 0)


def test_social_login_does_not_touch_an_already_revoked_token():
    """폐기는 삭제가 아니라 상태 전이라, 폐기된 행은 계속 남아 있고 걷을 대상이 아니다.

    `find_all` 이 `revoked_at=None` 을 안 걸면 여기서 빨개진다 — 그 순간 최초 폐기 시각이
    새 로그인 때마다 덮여 감사 로그의 근거가 무너진다.
    """
    revoked_before = NOW - timedelta(days=1)
    repo = FakeAuthPorts(
        context=membership_context(),
        stored_rows=(refresh_row(revoked_at=revoked_before),),
    )
    usecase = SocialLoginUsecase(
        repo,
        repo,
        FakeSocialVerifier(),
        session_token_service(repo, FakeTokenService(), token_id_factory=lambda: NEW_REFRESH_ID),
        clock=lambda: NOW,
    )

    usecase.execute(provider="kakao", credential_type="access_token", credential="provider-token")

    assert repo.revoke_calls == []
    assert repo.rows[OLD_REFRESH_ID].revoked_at == revoked_before
    assert repo.created_refresh_tokens[0].id == NEW_REFRESH_ID


def test_social_login_does_not_revoke_another_members_token():
    """걷는 축은 회원이다 — 경계가 없으면 남의 세션을 끊는다."""
    other_member = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a98")
    repo = FakeAuthPorts(
        context=membership_context(),
        stored_rows=(refresh_row(member_id=other_member),),
    )
    usecase = SocialLoginUsecase(
        repo,
        repo,
        FakeSocialVerifier(),
        session_token_service(repo, FakeTokenService(), token_id_factory=lambda: NEW_REFRESH_ID),
        clock=lambda: NOW,
    )

    usecase.execute(provider="kakao", credential_type="access_token", credential="provider-token")

    assert repo.revoke_calls == []
    assert repo.rows[OLD_REFRESH_ID].revoked_at is None


class FakeRedeemStoreInvitationUsecase:
    """`RedeemStoreInvitationUsecase` 대역 — 소비 **트랜잭션**의 결과만 흉내 낸다.

    2026-08-02 전에는 `FakeAuthPorts.redeem` 이 이 자리였다(원자 슬롯이 저장소에
    있었다). 소비 조율이 usecase 로 올라가면서 대역도 그 경계로 옮긴다 — `JoinStoreUsecase`
    가 보는 것은 "소비 결과를 주는 협력자" 하나다.

    ⚠️ 이 대역은 소비 **안쪽** 규칙(초대 폐기·사용·만료, 매장·회원 상태)을 하나도 안 잰다.
    그것을 재는 자리는 `tests/unit/test_redeem_store_invitation_usecase.py`(엔티티 콜백을
    실제로 먹이는 대역)와 실 DB 그물 `tests/integration/test_dashboard_invitation_api_db.py` 다.
    """

    def __init__(self, redeemed):
        self.redeemed = redeemed
        self.calls = []

    def execute(self, *, code, member_id, now):
        self.calls.append((member_id, code, now))
        return self.redeemed


def test_join_store_verifies_join_token_uses_invitation_transaction_and_issues_session():
    tokens = FakeTokenService()
    repo = FakeAuthPorts()
    redeem = FakeRedeemStoreInvitationUsecase(redeemed_result())
    # 소비 트랜잭션은 `redeem` 이 자기 안에서 지고, 세션 발급의 경계는 저장소 슬롯
    # (`replace_active`)이 진다 — 유스케이스는 어느 쪽도 열지 않는다(2026-08-04).
    usecase = JoinStoreUsecase(redeem, tokens, session_token_service(repo, tokens), clock=lambda: NOW)

    result = usecase.execute(join_store_token="join-store-token", invite_code="ABCD-1234")

    assert redeem.calls == [(MEMBER_ID, "ABCD-1234", NOW)]
    # 합류 직후 발급도 같은 조립을 탄다 — 새 행이 트랜잭션 안에서 만들어졌는가.
    assert repo.create_in_transaction == [True]
    assert (repo.uow.commits, repo.uow.rollbacks) == (1, 0)
    assert result == SessionIssued(
        member_id=MEMBER_ID,
        store_id=STORE_ID,
        store_role="owner",
        membership_status="active",
        access_token="access-1",
        refresh_token="refresh-1",
    )
    assert tokens.access_claims == [
        AccessTokenClaims(MEMBER_ID, STORE_ID, "owner", NOW + timedelta(minutes=15))
    ]
    assert repo.created_refresh_tokens[0].id == tokens.refresh_claims[0].token_id


@pytest.mark.parametrize("store_status", ["INACTIVE", "ARCHIVED"])
def test_join_store_rejects_non_active_store_after_transaction_result(store_status):
    repo = FakeAuthPorts()
    redeem = FakeRedeemStoreInvitationUsecase(redeemed_result(store_status=store_status))
    usecase = JoinStoreUsecase(redeem, FakeTokenService(), session_token_service(repo), clock=lambda: NOW)

    with pytest.raises(AppException) as exc_info:
        usecase.execute(join_store_token="join-store-token", invite_code="ABCD-1234")

    assert_error(exc_info, AuthErrorCode.STORE_NOT_ACTIVE)


def test_join_store_allows_onboarding_store_and_issues_session():
    # 연결 키는 ONBOARDING 매장에서 발급되므로, 소비 직후 세션 발급까지 통과해야 한다.
    repo = FakeAuthPorts()
    redeem = FakeRedeemStoreInvitationUsecase(redeemed_result(store_status="ONBOARDING"))
    usecase = JoinStoreUsecase(redeem, FakeTokenService(), session_token_service(repo), clock=lambda: NOW)

    result = usecase.execute(join_store_token="join-store-token", invite_code="ABCD-1234")

    assert result.membership_status == "active"
    assert result.access_token == "access-1"
    assert result.refresh_token == "refresh-1"


def test_join_store_staff_invite_on_onboarding_store_creates_active_staff_membership():
    # 제품 결정: 소비 완화는 owner뿐 아니라 staff/manager/viewer 초대에도 적용된다.
    tokens = FakeTokenService()
    tokens.access_to_verify = AccessTokenClaims(
        MEMBER_ID,
        STORE_ID,
        "staff",
        NOW + timedelta(minutes=15),
    )
    repo = FakeAuthPorts()
    redeem = FakeRedeemStoreInvitationUsecase(redeemed_result(store_status="ONBOARDING", store_role="staff"))
    usecase = JoinStoreUsecase(redeem, tokens, session_token_service(repo, tokens), clock=lambda: NOW)

    result = usecase.execute(join_store_token="join-store-token", invite_code="ABCD-1234")

    assert result.store_role == "staff"
    assert result.membership_status == "active"
    assert result.access_token == "access-1"


def test_dev_auth_token_disabled_rejects_token_issuance():
    repo = FakeAuthPorts(context=membership_context())
    usecase = DevAuthTokenUsecase(
        repo,
        repo,
        session_token_service(repo, FakeTokenService()),
        enabled=False,
        clock=lambda: NOW,
    )

    with pytest.raises(AppException) as exc_info:
        usecase.execute(member_id=MEMBER_ID, store_id=STORE_ID)

    assert_error(exc_info, AuthErrorCode.AUTH_DEV_TOKEN_DISABLED)
    assert repo.context_by_store_calls == []


def test_dev_auth_token_issues_session_for_existing_active_membership():
    tokens = FakeTokenService()
    repo = FakeAuthPorts(context=membership_context())
    usecase = DevAuthTokenUsecase(
        repo,
        repo,
        session_token_service(repo, tokens, token_id_factory=lambda: NEW_REFRESH_ID),
        enabled=True,
        clock=lambda: NOW,
    )

    result = usecase.execute(member_id=MEMBER_ID, store_id=STORE_ID)

    assert repo.context_by_store_calls == [(MEMBER_ID, STORE_ID)]
    assert result == SessionIssued(
        member_id=MEMBER_ID,
        store_id=STORE_ID,
        store_role="owner",
        membership_status="active",
        access_token="access-1",
        refresh_token="refresh-1",
    )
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
    repo = FakeAuthPorts(context=membership_context())
    usecase = DevAuthTokenUsecase(
        repo, repo, session_token_service(repo, tokens), enabled=True, clock=lambda: NOW
    )

    result = usecase.execute(member_id=None, store_id=None)

    assert repo.ensure_dev_context_calls == 1
    assert repo.context_by_store_calls == []
    assert result.access_token == "access-1"
    assert result.refresh_token == "refresh-1"


def test_refresh_revalidates_refresh_row_context_and_rotates_refresh_token():
    tokens = FakeTokenService()
    repo = FakeAuthPorts(context=membership_context(), refresh_row=refresh_row())
    usecase = RefreshTokenUsecase(
        repo,
        repo,
        tokens,
        session_token_service(repo, tokens, token_id_factory=lambda: NEW_REFRESH_ID),
        clock=lambda: NOW,
    )

    result = usecase.execute(refresh_token="refresh-token")

    assert repo.find_refresh_calls == [OLD_REFRESH_ID]
    assert repo.context_calls == [MEMBER_ID]
    # 회전은 "옛 행 폐기 + 새 행" 두 슬롯이고 **한 트랜잭션**이다. 옛 원자 `rotate` 가
    # 갈린 자리라, 둘 다 블록 **안에서** 일어났는지를 재야 경계가 새는 것을 잡는다.
    assert repo.revoke_calls == [(OLD_REFRESH_ID, NOW)]
    assert repo.update_in_transaction == [True]
    assert repo.create_in_transaction == [True]
    assert (repo.uow.commits, repo.uow.rollbacks) == (1, 0)
    # 저장소로 건너간 것은 스칼라 셋이 아니라 엔티티 하나다. 만료 시각은 엔티티가
    # `now + ttl` 로 산정했고 아래 클레임이 그 값을 받아 썼다 — 두 벌이 아니다.
    (created,) = repo.created_refresh_tokens
    assert created == RefreshToken(
        id=NEW_REFRESH_ID,
        member_id=MEMBER_ID,
        expires_at=NOW + timedelta(days=60),
        revoked_at=None,
        created_at=NOW,
    )
    assert (result.access_token, result.refresh_token) == ("access-1", "refresh-1")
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


def test_refresh_of_a_row_revoked_after_the_precheck_is_rejected_and_commits_nothing():
    """탈취 토큰의 동시 재사용 — 사전 검사와 회전 사이의 창을 U 의 락이 닫는다.

    `find` 는 아직 살아 있는 행을 주고(사전 `is_revoked()` 검사 통과), `update` 가 잠근 뒤
    복원하는 행은 이미 폐기돼 있다 — 실 DB 에서 경쟁하는 회전 둘 중 **나중** 것이 보는
    상태 그대로다. 구 원자 `rotate` 는 이것을 `WHERE … revoked_at IS NULL` + `rowcount != 1`
    로 잡았고, 지금은 `RefreshToken.revoke_for_rotation` 이 잡는다.

    ⚠️ **이 그물이 usecase 레벨에 있어야 한다.** 가드를 엔티티 테스트로만 재면, 회전 경로가
    실수로 `revoke`(조용히 멱등)를 쓰게 바뀌어도 초록이다 — 그 순간 훔친 refresh 로 새
    세션이 발급되고 새 행까지 커밋된다. 여기서는 그 둘이 다 빨개진다.
    """
    repo = FakeAuthPorts(
        context=membership_context(),
        refresh_row=refresh_row(),
        stored_rows=(refresh_row(revoked_at=NOW - timedelta(seconds=1)),),
    )
    tokens = FakeTokenService()
    usecase = RefreshTokenUsecase(
        repo,
        repo,
        tokens,
        session_token_service(repo, tokens, token_id_factory=lambda: NEW_REFRESH_ID),
        clock=lambda: NOW,
    )

    with pytest.raises(AppException) as exc_info:
        usecase.execute(refresh_token="refresh-token")

    assert_error(exc_info, AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED)
    assert repo.created_refresh_tokens == [], "실패한 회전인데 새 행이 만들어졌다"
    assert (repo.uow.commits, repo.uow.rollbacks) == (0, 1), "실패한 회전이 커밋됐다"
    # 최초 폐기 시각이 회전 시도로 덮이지 않았다.
    assert repo.rows[OLD_REFRESH_ID].revoked_at == NOW - timedelta(seconds=1)


def test_refresh_uses_configured_token_ttls():
    tokens = FakeTokenService()
    repo = FakeAuthPorts(context=membership_context(), refresh_row=refresh_row())
    usecase = RefreshTokenUsecase(
        repo,
        repo,
        tokens,
        session_token_service(
            repo,
            tokens,
            token_id_factory=lambda: NEW_REFRESH_ID,
            access_token_ttl=timedelta(minutes=4),
            refresh_token_ttl=timedelta(days=9),
        ),
        clock=lambda: NOW,
    )

    usecase.execute(refresh_token="refresh-token")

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
    repo = FakeAuthPorts(context=membership_context(), refresh_row=row)
    usecase = RefreshTokenUsecase(
        repo, repo, FakeTokenService(), session_token_service(repo), clock=lambda: NOW
    )

    with pytest.raises(AppException) as exc_info:
        usecase.execute(refresh_token="refresh-token")

    assert_error(exc_info, expected_error)


def _security_records(caplog, event: str) -> list:
    """`_obs` 네임스페이스에서 그 이벤트만 골라 낸다 — 판례는 device 갈래에 있다."""
    return [r for r in caplog.records if getattr(r, "_obs", {}).get("event") == event]


def test_refresh_of_a_revoked_row_leaves_a_security_signal(caplog):
    """**탐지의 유일한 신호다.** `security` 그룹에 이벤트가 이것 하나뿐이다.

    에러 코드만 재면 이 `logger.warning` 을 통째로 지워도 초록이다 — 훔친 토큰이 쓰인 것을
    운영에서 볼 방법이 사라지는데 아무 데도 안 빨개진다.
    """
    repo = FakeAuthPorts(context=membership_context(), refresh_row=refresh_row(revoked_at=NOW))
    usecase = RefreshTokenUsecase(
        repo, repo, FakeTokenService(), session_token_service(repo), clock=lambda: NOW
    )

    with pytest.raises(AppException), caplog.at_level("WARNING"):
        usecase.execute(refresh_token="refresh-token")

    records = _security_records(caplog, "auth_token_reuse")
    assert len(records) == 1, "폐기된 토큰의 재사용인데 탐지 신호가 없다"
    assert records[0]._obs["log_group"] == "security", (
        "그룹이 security 가 아니면 Loki 라벨이 갈려 탐지 질의에 안 걸린다"
    )


def test_refresh_reuse_signal_carries_a_fingerprint_not_the_token_id(caplog):
    """로그가 토큰 재발급의 재료가 되면 안 된다 — 원문 대신 지문만 싣는다."""
    repo = FakeAuthPorts(context=membership_context(), refresh_row=refresh_row(revoked_at=NOW))
    usecase = RefreshTokenUsecase(
        repo, repo, FakeTokenService(), session_token_service(repo), clock=lambda: NOW
    )

    with pytest.raises(AppException), caplog.at_level("WARNING"):
        usecase.execute(refresh_token="refresh-token")

    records = _security_records(caplog, "auth_token_reuse")
    # 신호 자체의 부재는 짝인 테스트가 잰다. 여기서 IndexError 로 죽으면 "지문이 틀렸다"와
    # "신호가 없다"가 한 실패로 뭉개져 무엇을 고쳐야 할지 안 보인다.
    assert records, "재사용 신호가 없어 지문을 잴 수 없다 — 짝인 신호 테스트를 먼저 보라"
    payload = records[0]._obs["payload"]
    assert str(OLD_REFRESH_ID) not in repr(payload), "token_id 원문이 로그에 실렸다"
    # 지문은 결정적이어야 한다 — 매번 다르면 같은 토큰을 이어 볼 수 없다.
    assert payload["token_id_hash"] == token_id_hash(OLD_REFRESH_ID)


def test_refresh_of_an_expired_row_leaves_no_security_signal(caplog):
    """**폐기와 만료를 가른 이유가 이것이다.**

    둘을 `is_usable(now)` 하나로 접으면 에러 코드는 여전히 갈려 나가므로 다른 그물은 전부
    초록인데, 만료가 탈취로 둔갑해 security 로그가 잡음으로 채워진다.
    """
    repo = FakeAuthPorts(
        context=membership_context(),
        refresh_row=refresh_row(expires_at=NOW - timedelta(seconds=1)),
    )
    usecase = RefreshTokenUsecase(
        repo, repo, FakeTokenService(), session_token_service(repo), clock=lambda: NOW
    )

    with pytest.raises(AppException), caplog.at_level("WARNING"):
        usecase.execute(refresh_token="refresh-token")

    assert _security_records(caplog, "auth_token_reuse") == [], "만료는 탈취가 아닌데 재사용 신호가 남았다"


@pytest.mark.parametrize("store_status", ["INACTIVE", "ARCHIVED"])
def test_refresh_rejects_context_on_non_active_store(store_status):
    repo = FakeAuthPorts(context=membership_context(store_status=store_status), refresh_row=refresh_row())
    usecase = RefreshTokenUsecase(
        repo, repo, FakeTokenService(), session_token_service(repo), clock=lambda: NOW
    )

    with pytest.raises(AppException) as exc_info:
        usecase.execute(refresh_token="refresh-token")

    assert_error(exc_info, AuthErrorCode.STORE_NOT_ACTIVE)


def test_refresh_allows_context_on_onboarding_store():
    repo = FakeAuthPorts(context=membership_context(store_status="ONBOARDING"), refresh_row=refresh_row())
    tokens = FakeTokenService()
    usecase = RefreshTokenUsecase(
        repo,
        repo,
        tokens,
        session_token_service(repo, tokens, token_id_factory=lambda: NEW_REFRESH_ID),
        clock=lambda: NOW,
    )

    result = usecase.execute(refresh_token="refresh-token")

    assert (result.access_token, result.refresh_token) == ("access-1", "refresh-1")


def test_logout_revokes_refresh_token_and_treats_already_revoked_row_as_success():
    active_repo = FakeAuthPorts(refresh_row=refresh_row())
    active_usecase = LogoutUsecase(active_repo, FakeTokenService(), clock=lambda: NOW)

    active_result = active_usecase.execute(refresh_token="refresh-token")

    revoked_repo = FakeAuthPorts(refresh_row=refresh_row(revoked_at=NOW))
    revoked_usecase = LogoutUsecase(revoked_repo, FakeTokenService(), clock=lambda: NOW)
    revoked_result = revoked_usecase.execute(refresh_token="refresh-token")

    assert active_result.logged_out is True
    # U 의 콜백이 실제로 `revoke(now=…)` 를 먹였는지까지 본다 — "update 를 불렀다"만
    # 재면 콜백이 no-op 으로 바뀌어도 초록이다.
    assert active_repo.revoke_calls == [(OLD_REFRESH_ID, NOW)]
    assert revoked_result.logged_out is True
    assert revoked_repo.revoke_calls == []


@pytest.mark.parametrize(
    "row, expected_error",
    [
        # 대조는 같은 코드로 나가는 것이 계약이다 — "그 토큰은 있는데 주인이 다르다"를
        # 알려 주면 대조 자체가 탐색 도구가 된다.
        (None, AuthErrorCode.AUTH_TOKEN_INVALID),
        (
            refresh_row(member_id=UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a99")),
            AuthErrorCode.AUTH_TOKEN_INVALID,
        ),
    ],
)
def test_logout_rejects_unknown_or_mismatched_refresh_token_rows(row, expected_error):
    """**전 판본은 이름이 거짓말이었다**(2026-08-05).

    `..._unknown_or_expired_...` 라고 해 놓고 본문은 `refresh_row=None` 하나만 쟀다. 소유주
    대조가 사정거리 밖이었고, 회전 경로(`test_refresh_rejects_...`)는 같은 대조를 네 케이스로
    재고 있었다 — 같은 판정이 한쪽만 무방비였다.

    이름에 있던 `expired` 는 뺐다. **만료는 이제 거절이 아니다**(은수 결정, 2026-08-05) —
    그 갈래는 아래 짝인 테스트가 성공 쪽에서 잰다. id 불일치도 따로 뺐다: 여기서 재려면
    조회가 줄 행과 U 슬롯이 찾을 행을 다르게 심어야 해서, 세팅이 다른 짝을 아래 뒀다.

    NOTE **`matches` 의 `token_id` 비교는 여기서 못 잰다 — 실물이 도달하지 못한다.**
    `find(claims.token_id)` 가 `WHERE id = :token_id` 라 반환 행의 `id` 는 언제나 그 값이다.
    그 인자를 재려고 더블에 어긋난 행을 심으면 U 슬롯의 부재 경로가 같은 코드를 던져
    **무엇이 잡았는지 구별이 안 된다**. 살아 있는 대조는 `member_id` 하나다.
    """
    repo = FakeAuthPorts(refresh_row=row)
    usecase = LogoutUsecase(repo, FakeTokenService(), clock=lambda: NOW)

    with pytest.raises(AppException) as exc_info:
        usecase.execute(refresh_token="refresh-token")

    assert_error(exc_info, expected_error)
    assert repo.revoke_calls == [], "거절했는데 폐기가 일어났다"


def test_logout_of_an_expired_row_succeeds_and_still_revokes_it():
    """**만료를 거절하지 않는다**(은수 결정, 2026-08-05).

    전에는 `AUTH_TOKEN_EXPIRED` 로 막았다. 멱등을 내세우면서 만료만 실패로 돌려주는 것이
    앞뒤가 안 맞았고, 사용자는 "로그아웃하려는데 못 한다"를 받는다.

    그냥 성공시키는 데 그치지 않고 **폐기까지 한다** — 만료 행이라도 `revoked_at` 이 비어
    있으면 부분 유니크상 활성 슬롯을 차지한다. `revoke` 는 만료 여부를 안 보므로 검사를
    걷는 것만으로 이 동작이 나온다.
    """
    repo = FakeAuthPorts(refresh_row=refresh_row(expires_at=NOW - timedelta(seconds=1)))
    usecase = LogoutUsecase(repo, FakeTokenService(), clock=lambda: NOW)

    result = usecase.execute(refresh_token="refresh-token")

    assert result.logged_out is True
    assert repo.revoke_calls == [(OLD_REFRESH_ID, NOW)], "만료 행을 폐기하지 않았다"


def test_logout_rejects_a_row_whose_id_is_not_the_submitted_one():
    """**조회가 엉뚱한 행을 줘도 걸러진다** — `matches` 의 `token_id` 비교가 그것을 진다.

    포트 계약(`RefreshTokenRepository.find`)은 *"토큰 하나를 찾는다"* 까지만 말하고 **반환 행의 `id`
    가 인자와 같다고 약속하지 않는다.** 오늘 Postgres 구현이 `WHERE id = :token_id` 인 것은
    그 구현의 성질이지 계약이 아니고, 실제로 이 파일의 더블은 인자를 무시한다.

    세팅이 둘로 갈리는 이유: `refresh_row` 는 조회가 **돌려줄** 행이고, `stored_rows` 는 U
    슬롯이 **찾을** 행이다. 둘을 다르게 두어야 대조를 걷었을 때 폐기가 실제로 성공하고,
    그래야 이 그물이 "다른 이유로 난 예외"에 속지 않는다.
    """
    other_id = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a98")
    repo = FakeAuthPorts(
        refresh_row=refresh_row(token_id=other_id),
        stored_rows=(refresh_row(),),
    )
    usecase = LogoutUsecase(repo, FakeTokenService(), clock=lambda: NOW)

    with pytest.raises(AppException) as exc_info:
        usecase.execute(refresh_token="refresh-token")

    assert_error(exc_info, AuthErrorCode.AUTH_TOKEN_INVALID)
    assert repo.revoke_calls == [], "제출된 것과 다른 행인데 폐기가 일어났다"


def test_logout_leaves_an_audit_trail_with_a_fingerprint(caplog):
    """로그아웃은 감사 대상이다 — 누가 언제 세션을 끊었는지가 남아야 한다."""
    repo = FakeAuthPorts(refresh_row=refresh_row())
    usecase = LogoutUsecase(repo, FakeTokenService(), clock=lambda: NOW)

    with caplog.at_level("INFO"):
        usecase.execute(refresh_token="refresh-token")

    records = [r for r in caplog.records if getattr(r, "_obs", {}).get("event") == "auth_logout"]
    assert len(records) == 1, "로그아웃했는데 감사가 안 남았다"
    assert records[0]._obs["log_group"] == "audit"
    payload = records[0]._obs["payload"]
    # 회전 경로와 같은 규율 — 토큰 식별자는 지문으로만 나간다.
    assert str(OLD_REFRESH_ID) not in repr(payload), "token_id 원문이 로그에 실렸다"
    assert payload["token_id_hash"] == token_id_hash(OLD_REFRESH_ID)


def test_logout_of_an_already_revoked_row_still_leaves_an_audit_trail(caplog):
    """**폐기를 건너뛴 호출도 감사에 남는다**(은수 결정, 2026-08-05).

    요청이 왔고 그 세션은 끝났다는 사실이 같으므로 로그아웃으로 센다 — 감사는 저장소가
    무엇을 바꿨나가 아니라 누가 무엇을 요구했나의 기록이다. 짝인 테스트가 "남는다"만 재면
    이 갈래에서 감사가 사라져도 초록이라, 두 번째 호출을 따로 잰다.
    """
    repo = FakeAuthPorts(refresh_row=refresh_row(revoked_at=NOW))
    usecase = LogoutUsecase(repo, FakeTokenService(), clock=lambda: NOW)

    with caplog.at_level("INFO"):
        usecase.execute(refresh_token="refresh-token")

    records = [r for r in caplog.records if getattr(r, "_obs", {}).get("event") == "auth_logout"]
    assert len(records) == 1, "폐기를 건너뛰었다고 감사까지 건너뛰었다"
    assert repo.revoke_calls == [], "이미 폐기된 행을 다시 폐기했다"


def test_logout_that_rejects_leaves_no_audit_trail(caplog):
    """안 끊었는데 끊었다고 남으면 감사가 거짓이 된다 — device 갈래의 같은 판례를 따른다."""
    repo = FakeAuthPorts(refresh_row=None)
    usecase = LogoutUsecase(repo, FakeTokenService(), clock=lambda: NOW)

    with caplog.at_level("INFO"), pytest.raises(AppException):
        usecase.execute(refresh_token="refresh-token")

    audits = [r for r in caplog.records if getattr(r, "_obs", {}).get("log_group") == "audit"]
    assert audits == [], f"거절했는데 감사가 남았다: {[r._obs['event'] for r in audits]}"


def test_get_current_session_verifies_access_token_revalidates_db_and_returns_session_with_auth_me_data():
    repo = FakeAuthPorts(context=membership_context())
    usecase = ResolveMobileSessionUsecase(repo, FakeTokenService())

    result = usecase.execute(access_token="access-token")

    assert repo.context_calls == []
    assert repo.context_by_store_calls == [(MEMBER_ID, STORE_ID)]
    assert isinstance(result, MobileSession)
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
    usecase = ResolveMobileSessionUsecase(FakeAuthPorts(context=membership_context()), tokens)

    with pytest.raises(AppException) as exc_info:
        usecase.execute(access_token="access-token")

    assert_error(exc_info, AuthErrorCode.AUTH_TOKEN_INVALID)


def test_get_current_session_rejects_invalid_token_and_non_active_store():
    usecase = ResolveMobileSessionUsecase(
        FakeAuthPorts(context=membership_context(store_status="INACTIVE")),
        FakeTokenService(),
    )

    with pytest.raises(AppException) as invalid_header:
        usecase.execute(access_token="invalid-token")
    with pytest.raises(AppException) as inactive_store:
        usecase.execute(access_token="access-token")

    assert_error(invalid_header, AuthErrorCode.AUTH_TOKEN_INVALID)
    assert_error(inactive_store, AuthErrorCode.STORE_NOT_ACTIVE)


def test_get_current_session_allows_onboarding_store():
    # 온보딩 중 매장에 연결된 세션도 /auth/me·모바일 요청이 계속 동작해야 한다.
    usecase = ResolveMobileSessionUsecase(
        FakeAuthPorts(context=membership_context(store_status="ONBOARDING")),
        FakeTokenService(),
    )

    result = usecase.execute(access_token="access-token")

    assert isinstance(result, MobileSession)
    assert result.store_id == str(STORE_ID)


@pytest.mark.parametrize("store_status", ["INACTIVE", "ARCHIVED"])
def test_get_current_session_can_skip_store_status_gate_for_settings(store_status):
    usecase = ResolveMobileSessionUsecase(
        FakeAuthPorts(context=membership_context(store_status=store_status)),
        FakeTokenService(),
    )

    result = usecase.execute(access_token="access-token", allow_inactive_store=True)

    assert isinstance(result, MobileSession)
    assert result.store_id == str(STORE_ID)


def test_get_current_session_rejects_when_member_has_no_membership_for_store():
    """매장 격리: 토큰의 (member, store)로 활성 멤버십을 못 찾으면 세션 거부.

    다른 매장을 가리키는 토큰(=그 매장 멤버가 아님)은 여기서 막힌다. 실 SQL 격리는
    tests/integration/test_mobile_store_isolation_db.py 에서 2매장으로 검증.
    """
    usecase = ResolveMobileSessionUsecase(FakeAuthPorts(context=None), FakeTokenService())

    with pytest.raises(AppException) as exc_info:
        usecase.execute(access_token="access-token")

    assert_error(exc_info, AuthErrorCode.AUTH_MEMBERSHIP_NOT_FOUND)


def test_get_current_session_rejects_archived_membership_context():
    usecase = ResolveMobileSessionUsecase(
        FakeAuthPorts(context=membership_context(membership_status="archived")),
        FakeTokenService(),
    )

    with pytest.raises(AppException) as exc_info:
        usecase.execute(access_token="access-token")

    assert_error(exc_info, AuthErrorCode.AUTH_MEMBERSHIP_NOT_FOUND)
