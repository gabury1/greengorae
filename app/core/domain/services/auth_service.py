"""domain · Service — 세션을 열어도 되는지 판정하고, 무엇을 발급할지 정한다.

목적: 회원·소속·매장 상태로 세션 허용을 가르고, 허용되면 토큰을 세운다.
핵심 책임: 게이트 셋(`ensure_*`)과 발급 둘(`issue_*`). TTL 정책값도 여기 산다.
경계: **트랜잭션을 열지 않는다**(Service 부품 §8). 폐기+삽입을 한 덩어리로 묶는 일은
      저장 불변식이라 저장소가 진다(`AuthRepository.replace_active`).
주요 협력자: AuthRepository(정본) · TokenIssuer(서명). 둘 다 포트라 JWT 도 DB 도 모른다.

**왜 발급까지 도메인인가.** "소속이 없으면 세션 대신 가입 토큰"은 사업 규칙이다. 다만 사업
규칙이냐가 층을 가르지는 않는다 — 응용도 절차를 담는다. 여기 두는 진짜 이유는 **찾는 자리를
하나로 만들기 위해서다**(은수 결정, 2026-07-29): "가입 토큰 규칙 어디 있어?"에 도메인만 열면
답이 나오게.

    "소속 없으면 세션 불가"    어기면 store_id 없는 토큰이 생긴다 → 불변식
    "대신 가입 토큰을 준다"     어겨도 데이터는 멀쩡하다          → 절차
"""

from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from app.common.error import AppException, AuthErrorCode
from app.core.domain.models.auth.read_models import AuthMember, AuthMembershipContext
from app.core.domain.models.member.enums.membership_status import MembershipStatus
from app.core.domain.models.auth.refresh_token import RefreshToken
from app.core.domain.models.member.member import Member, is_usable_state
from app.core.ports.contracts.session import SessionTokens
from app.core.ports.external.auth_token import (
    AccessTokenClaims,
    JoinStoreTokenClaims,
    RefreshTokenClaims,
    TokenIssuer,
)
from app.core.ports.repositories.auth_repository import AuthRepository

# access 는 짧게(탈취 노출 최소) · refresh 는 길게(재로그인 빈도) · 가입 토큰은 아주 짧게.
# 로그인·재발급 유스케이스가 기본값으로 공유한다.
ACCESS_TOKEN_TTL = timedelta(minutes=15)
REFRESH_TOKEN_TTL = timedelta(days=60)
JOIN_STORE_TOKEN_TTL = timedelta(minutes=10)


def ensure_member_allowed(member: AuthMember | Member) -> None:
    """회원 개인 수준의 게이트 — 계정이 못 쓰는 상태면 세션 발급 자체를 막는다.

    소속·매장 수준은 `ensure_session_context_allowed` 가 본다.
    """
    if not is_usable_state(member.status, member.withdrawn_at):
        raise AppException(AuthErrorCode.AUTH_MEMBER_NOT_ALLOWED)


def ensure_session_context_allowed(
    context: AuthMembershipContext | None,
    *,
    require_active_store: bool = True,
) -> AuthMembershipContext:
    """회원+소속+매장을 한 번에 보는 종합 게이트. 통과하면 그 컨텍스트를 그대로 돌려준다.

    검증과 반환을 겸하는 이유는 호출부가 통과한 값을 바로 이어 쓰기 때문이다 — 다시
    꺼내면 `None` 검사가 한 벌 더 생긴다.

    Args:
        context: 없으면(소속 없음) 거절이다. "아직 소속이 없다"를 가입 유도로 다루는 것은
            호출부 몫이고, 여기서는 세션을 못 연다는 사실만 말한다.
        require_active_store: `False` 면 매장 상태만 건너뛴다 — 연결키 소비처럼 매장이
            아직 준비 중일 때 도는 흐름이 있다.
    Raises:
        AppException: 소속이 없거나 비활성이면 `AUTH_MEMBERSHIP_NOT_FOUND`,
            매장이 쓸 수 없는 상태면 `AUTH_STORE_NOT_ACTIVE`.
    """
    if context is None:
        raise AppException(AuthErrorCode.AUTH_MEMBERSHIP_NOT_FOUND)
    ensure_member_allowed(context.member)
    if context.membership.status is not MembershipStatus.ACTIVE:
        raise AppException(AuthErrorCode.AUTH_MEMBERSHIP_NOT_FOUND)
    # 조건의 정본은 `StoreStatus.is_connectable` 이다 — 연결 키가 ONBOARDING 매장에서
    # 발급·소비되므로 세션도 거기까지 열린다.
    if require_active_store and not context.store.status.is_connectable:
        raise AppException(AuthErrorCode.AUTH_STORE_NOT_ACTIVE)
    return context


def ensure_access_claim_matches_context(
    claims: AccessTokenClaims,
    context: AuthMembershipContext,
) -> None:
    """토큰이 든 매장·역할이 **지금**과 같은지 본다.

    토큰은 과거에 서명됐고 그 사이 소속이 옮겨지거나 역할이 내려갔을 수 있다 — 안 보면
    옛 권한으로 계속 들어온다.
    """
    if claims.store_id != context.store.id or claims.store_role != context.membership.store_role:
        raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)


def issue_session_tokens(
    repository: AuthRepository,
    token_issuer: TokenIssuer,
    context: AuthMembershipContext | None,
    *,
    now: datetime,
    token_id_factory: Callable[[], UUID] | None = uuid4,
    access_token_ttl: timedelta = ACCESS_TOKEN_TTL,
    refresh_token_ttl: timedelta = REFRESH_TOKEN_TTL,
) -> SessionTokens:
    """세션 토큰쌍을 발급하고 refresh 행을 남긴다. 소속이 없거나 잘못됐으면 거부한다.

    1. 게이트를 태운다 — 여기서 걸리면 아무것도 안 쓴다.
    2. 클레임과 refresh 엔티티를 세운다.
    3. 활성 토큰을 갈아 끼운다(폐기+삽입은 저장소가 한 덩어리로 진다).
    4. **서명은 그 뒤다** — DB 를 쥔 채 서명하면 창만 길어진다.

    `now`·`token_id_factory`·TTL 을 전부 인자로 받는 이유는 부작용(시각·랜덤)을 바깥으로
    밀어내 테스트가 결정적이게 하기 위해서다.

    Raises:
        AppException: 게이트가 거절하면. "아직 소속이 없다"와 "소속이 잘못됐다"를 가르는
            것은 호출부다 — 전자는 `issue_join_store_token` 으로 간다.
    """
    allowed = ensure_session_context_allowed(context)
    token_id_factory = token_id_factory or uuid4
    access_claims = AccessTokenClaims(
        member_id=allowed.member.id,
        store_id=allowed.store.id,
        store_role=allowed.membership.store_role,
        expires_at=now + access_token_ttl,
    )
    token = RefreshToken.issue(
        id=token_id_factory(),
        member_id=allowed.member.id,
        now=now,
        ttl=refresh_token_ttl,
    )
    refresh_claims = RefreshTokenClaims(
        token_id=token.id,
        member_id=token.member_id,
        expires_at=token.expires_at,
    )
    repository.replace_active(allowed.member.id, token, now=now)
    return SessionTokens(
        access_token=token_issuer.issue_access_token(access_claims),
        refresh_token=token_issuer.issue_refresh_token(refresh_claims),
    )


def issue_join_store_token(
    token_issuer: TokenIssuer,
    member_id: UUID,
    *,
    now: datetime,
    join_store_token_ttl: timedelta = JOIN_STORE_TOKEN_TTL,
) -> str:
    """매장 가입 토큰 한 장. **저장하지 않는다** — 서명만 하고 끝이다.

    세션은 (회원, 매장, 역할) 삼중항이라 소속 없이는 성립하지 않는다(`AccessTokenClaims` 가
    `store_id`·`store_role` 을 필수로 요구한다). 소속이 **아직 없는** 회원에게 주는 것이 이
    토큰이고, 소속이 **잘못된**(정지·보관·비활성 매장) 회원은 거부다.

    둘 중 무엇을 줄지 고르는 것은 로그인 시나리오의 모양이라 호출부가 진다.
    """
    return token_issuer.issue_join_store_token(
        JoinStoreTokenClaims(member_id=member_id, expires_at=now + join_store_token_ttl)
    )
