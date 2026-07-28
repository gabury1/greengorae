"""세션 토큰쌍(access/refresh)을 발급하는 헬퍼와 토큰 TTL 정책 상수."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from app.core.domain.models.auth.values.session_access import NeedsStoreJoin
from app.core.domain.services.auth_service import decide_session_access
from app.core.ports.repositories.auth_repository import AuthMembershipContext, AuthRepository
from app.core.ports.external.auth_token import (
    AccessTokenClaims,
    JoinStoreTokenClaims,
    RefreshTokenClaims,
    TokenIssuer,
)


# 토큰 수명 정책 — access 는 짧게(탈취 노출 최소), refresh 는 길게(재로그인 빈도 완화),
# join_store 는 매장 연결키라 아주 짧게. 로그인·재발급 유스케이스가 기본값으로 공유한다.
ACCESS_TOKEN_TTL = timedelta(minutes=15)
REFRESH_TOKEN_TTL = timedelta(days=60)
JOIN_STORE_TOKEN_TTL = timedelta(minutes=10)


# 로그인/재발급 유스케이스의 핵심 조율 함수 — access·refresh 토큰쌍을 발급한다.
# 흐름: ①access/refresh 클레임 구성(now+TTL 로 만료 산정) ②TokenIssuer 포트로 각 토큰 서명
#       ③refresh 토큰 id 를 AuthRepository 에 저장(이후 회전·폐기 검증의 근거) ④두 토큰 반환.
# now·token_id_factory·TTL 을 전부 인자로 받아 부작용(시간·랜덤)을 바깥에서 통제 →
# 테스트에서 결정적으로 재현 가능. 인프라는 두 포트를 통해서만 닿는다(어댑터/JWT 라이브러리 모름).
def issue_session_token_pair(
    repository: AuthRepository,
    token_issuer: TokenIssuer,
    context: AuthMembershipContext,
    now: datetime,
    token_id_factory: Callable[[], UUID] | None = uuid4,
    access_token_ttl: timedelta = ACCESS_TOKEN_TTL,
    refresh_token_ttl: timedelta = REFRESH_TOKEN_TTL,
) -> tuple[str, str]:
    """access·refresh 토큰쌍을 발급하고 refresh id 를 저장한 뒤 (access, refresh) 를 반환한다."""
    # 호출측이 token_id_factory=None 을 넘겨도 안전하도록 uuid4 로 복구(기본 인자 우회 방어).
    token_id_factory = token_id_factory or uuid4
    access_claims = AccessTokenClaims(
        member_id=context.member.id,
        store_id=context.store.id,
        store_role=context.membership.store_role,
        expires_at=now + access_token_ttl,
    )
    refresh_claims = RefreshTokenClaims(
        token_id=token_id_factory(),
        member_id=context.member.id,
        expires_at=now + refresh_token_ttl,
    )
    access_token = token_issuer.issue_access_token(access_claims)
    refresh_token = token_issuer.issue_refresh_token(refresh_claims)
    # refresh 토큰 id 를 저장소에 남겨야 이후 재발급/폐기 검증이 가능(회전·무효화의 근거).
    repository.create_refresh_token(
        refresh_claims.token_id,
        refresh_claims.member_id,
        refresh_claims.expires_at,
    )
    return access_token, refresh_token

@dataclass(frozen=True)
class SessionIssued:
    """세션이 열렸다 — 매장이 정해진 상태의 결과."""

    member_id: UUID
    store_id: UUID
    store_role: str
    membership_status: str
    access_token: str
    refresh_token: str


@dataclass(frozen=True)
class StoreJoinRequired:
    """아직 매장 소속이 없다 — 세션 대신 가입 토큰을 준다.

    매장 관련 필드가 없는 것이 요점이다. 전에는 두 결과가 같은 dict 모양을 공유해서
    `membership_status="none"` 이라는 **없는 상태값을 지어내야** 했다. 형태를 가르면
    지어낼 자리 자체가 사라진다.
    """

    member_id: UUID
    join_store_token: str


TokenIssueResult = SessionIssued | StoreJoinRequired


# 토큰 발급의 단일 진입점 — "회원 id 를 주면 지금 줄 수 있는 것을 준다".
#
# 세 유스케이스(소셜 로그인·매장 가입·개발용 발급)가 각자 "검증 → 발급 → 응답 조립"을 반복하고
# 있었고, 조립한 모양이 서로 달랐다(4키/8키). 같은 개념을 세 곳이 다르게 표현하던 것을 여기로 모은다.
#
# store_id 를 받는 이유: 오늘(20260728_0001) "한 회원 = 활성 매장 1곳" 제약을 걷어내 활성 멤버십이
# 여러 개일 수 있다. 어느 매장인지 아는 호출자(매장 가입 직후 등)는 반드시 지정해야 한다 —
# 안 그러면 방금 가입한 매장이 아닌 다른 매장 세션이 나올 수 있다.
def issue_tokens(
    repository: AuthRepository,
    token_issuer: TokenIssuer,
    member_id: UUID,
    *,
    now: datetime,
    store_id: UUID | None = None,
    context: AuthMembershipContext | None = None,
    token_id_factory: Callable[[], UUID] | None = uuid4,
    access_token_ttl: timedelta = ACCESS_TOKEN_TTL,
    refresh_token_ttl: timedelta = REFRESH_TOKEN_TTL,
    join_store_token_ttl: timedelta = JOIN_STORE_TOKEN_TTL,
) -> TokenIssueResult:
    """회원에게 지금 줄 수 있는 토큰을 발급한다.

    Args:
        store_id: 지정하면 그 매장 세션. 생략하면 활성 멤버십 중에서 고른다.
        context: 이미 손에 쥔 컨텍스트가 있으면 넘긴다(매장 가입 직후 등) — 재조회를 아낀다.
    """
    if context is None:
        context = (
            repository.find_active_membership_context_by_member_id_and_store_id(member_id, store_id)
            if store_id is not None
            else repository.find_active_membership_context_by_member_id(member_id)
        )

    access = decide_session_access(context)
    if isinstance(access, NeedsStoreJoin):
        return StoreJoinRequired(
            member_id=member_id,
            join_store_token=token_issuer.issue_join_store_token(
                JoinStoreTokenClaims(member_id=member_id, expires_at=now + join_store_token_ttl)
            ),
        )

    allowed = access.context
    access_token, refresh_token = issue_session_token_pair(
        repository,
        token_issuer,
        allowed,
        now,
        token_id_factory,
        access_token_ttl,
        refresh_token_ttl,
    )
    return SessionIssued(
        member_id=allowed.member.id,
        store_id=allowed.store.id,
        store_role=allowed.membership.store_role,
        membership_status=allowed.membership.status,
        access_token=access_token,
        refresh_token=refresh_token,
    )
