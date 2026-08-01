"""인증 도메인 서비스 — 세션을 열어도 되는지 판정하고, 회원에게 무엇을 발급할지 정한다.

**왜 발급까지 도메인인가.** "매장 소속이 없으면 세션 대신 매장 가입 토큰을 준다"는 사업 규칙이다.
전에는 이 부분이 application 에 있었고 근거는 "토큰은 도메인 어휘가 아니다"였는데, 그 논거가
헐거웠다 — 사업 규칙이냐 아니냐는 층을 가르는 기준이 아니다. 응용도 사업 규칙(절차)을 담는다.

기준을 다시 세우면 이렇게 갈린다.

    "소속 없으면 세션 불가"      어기면 store_id 없는 토큰이 생긴다 → 불변식
    "대신 가입 토큰을 준다"       어겨도 데이터는 멀쩡하다          → 절차

둘 다 사업 규칙이고 후자는 절차다. 그럼에도 도메인에 두는 이유는 **찾는 자리를 하나로 만들기
위해서다**(은수 결정, 2026-07-29) — "가입 토큰 규칙 어디 있어?"에 도메인만 열면 답이 나오게.

이 모듈은 포트(`AuthRepository`·`TokenIssuer`)를 부른다. 계약이 허용하는 방향이고
(`domain.services → ports`, 의존성 역전), `savings_estimate_service` 에 전례가 있다.
인프라는 포트 뒤에 있으므로 여기서는 JWT 도 DB 도 모른다.

**판정 타입을 두지 않는 이유.** 한때 `SessionAllowed`/`NeedsStoreJoin` 이라는 중간 타입으로
판정 결과를 실어 날랐다. 판정은 도메인, 실행은 응용이라 경계를 넘길 운반체가 필요했기 때문이다.
발급이 이 파일로 들어오면서 그 경계가 사라졌고, 만들자마자 풀어 버리는 배관만 남아 걷어냈다.
밖으로 나가는 결과 타입(`SessionIssued`/`StoreJoinRequired`)은 남되 자리가 다르다 —
경계를 건너는 값이라 `ports/contracts/session.py` 에 산다(저장소 반환값·토큰 클레임과 같은 자리).
"""

from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from app.core.domain.models.member.member import Member, is_usable_state
from app.common.error import AppException, AuthErrorCode
from app.core.domain.models.auth.read_models import AuthMember, AuthMembershipContext
from app.core.domain.models.auth.refresh_token import RefreshToken
from app.core.ports.contracts.session import (
    SessionTokens,
    StoreJoinToken,
    TokenGrant,
)
from app.core.ports.repositories.auth_repository import AuthRepository
from app.core.ports.external.auth_token import (
    AccessTokenClaims,
    JoinStoreTokenClaims,
    RefreshTokenClaims,
    TokenIssuer,
)


# 이메일 정규화 규칙 — 앞뒤 공백 제거 + 소문자화. None(이메일 미제공)은 그대로 None.
#
# TODO(Email 값객체로 흡수): `Email` 값객체의 `_normalize` 가 같은 규칙을 갖고 있다(두 소유자).
#   호출부 3곳 중 대시보드 생성·수정 경로는 엔티티가 뒤에서 다시 정규화해 **이중 정규화**다.
#   None 을 그대로 흘리는 계약만 값객체 쪽에서 정하면 이 함수는 사라진다.
def normalize_email(email: str | None) -> str | None:
    return email.strip().lower() if email else None


# 회원 개인 수준의 세션 허용 게이트.
# 계정이 active 가 아니거나 탈퇴 흔적(withdrawn_at)이 있으면 세션 발급 자체를 막는다.
# (멤버십·매장 수준 검사는 아래 ensure_session_context_allowed 가 담당 — 책임 분리)
def ensure_member_allowed(member: AuthMember | Member) -> None:
    if not is_usable_state(member.status, member.withdrawn_at):
        raise AppException(AuthErrorCode.AUTH_MEMBER_NOT_ALLOWED)


# 멤버십 컨텍스트(회원+멤버십+매장) 전체를 검증하는 종합 게이트.
# 순서대로 ①컨텍스트 존재 ②회원 허용 ③멤버십 active ④매장 상태를 확인하고,
# 통과하면 그대로 컨텍스트를 돌려줘 호출측이 이어서 쓰게 한다(검증+통과 반환 겸용).
# require_active_store=False 로 부르면 매장 상태 검사만 건너뛴다(연결키 소비 등 특수 흐름).
def ensure_session_context_allowed(
    context: AuthMembershipContext | None,
    *,
    require_active_store: bool = True,
) -> AuthMembershipContext:
    if context is None:
        raise AppException(AuthErrorCode.AUTH_MEMBERSHIP_NOT_FOUND)
    ensure_member_allowed(context.member)
    if context.membership.status != "active":
        raise AppException(AuthErrorCode.AUTH_MEMBERSHIP_NOT_FOUND)
    # 연결 키는 ONBOARDING 매장에서 발급/소비되므로 세션도 ONBOARDING까지 허용한다.
    # (INACTIVE/ARCHIVED는 계속 거부 — 소비 게이트와 동일한 기준)
    if require_active_store and context.store.status not in ("ACTIVE", "ONBOARDING"):
        raise AppException(AuthErrorCode.AUTH_STORE_NOT_ACTIVE)
    return context


# 액세스 토큰 클레임이 "현재" 멤버십 컨텍스트와 여전히 일치하는지 확인하는 게이트.
# 토큰은 과거에 발급됐으므로 그 사이 매장/역할이 바뀌었을 수 있다 — 옛 권한으로
# 접근하는 걸 막기 위해 store_id·store_role 이 어긋나면 토큰을 무효 처리한다.
def ensure_access_claim_matches_context(
    claims: AccessTokenClaims,
    context: AuthMembershipContext,
) -> None:
    if claims.store_id != context.store.id or claims.store_role != context.membership.store_role:
        raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)


# 토큰 수명 정책 — access 는 짧게(탈취 노출 최소), refresh 는 길게(재로그인 빈도 완화),
# join_store 는 매장 연결키라 아주 짧게. 로그인·재발급 유스케이스가 기본값으로 공유한다.
ACCESS_TOKEN_TTL = timedelta(minutes=15)
REFRESH_TOKEN_TTL = timedelta(days=60)
JOIN_STORE_TOKEN_TTL = timedelta(minutes=10)


# 세션 토큰쌍을 만들고 refresh id 를 남긴다 — `grant_session` 의 내부 단계.
# 흐름: ①access/refresh 클레임 구성(now+TTL 로 만료 산정) ②TokenIssuer 포트로 각 토큰 서명
#       ③refresh 토큰 id 를 AuthRepository 에 저장(이후 회전·폐기 검증의 근거) ④두 토큰 반환.
# now·token_id_factory·TTL 을 전부 인자로 받아 부작용(시간·랜덤)을 바깥에서 통제 →
# 테스트에서 결정적으로 재현 가능. 인프라는 두 포트를 통해서만 닿는다(어댑터/JWT 라이브러리 모름).
def _issue_session_token_pair(
    repository: AuthRepository,
    token_issuer: TokenIssuer,
    context: AuthMembershipContext,
    now: datetime,
    token_id_factory: Callable[[], UUID] | None = uuid4,
    access_token_ttl: timedelta = ACCESS_TOKEN_TTL,
    refresh_token_ttl: timedelta = REFRESH_TOKEN_TTL,
    rotate_from: UUID | None = None,
) -> SessionTokens:
    """access·refresh 토큰쌍을 발급하고 refresh id 를 저장한 뒤 돌려준다.

    `rotate_from` 을 주면 그 refresh 토큰을 **폐기하며** 새 것으로 교체한다(재발급 경로).
    새로 만드는 것과 교체하는 것을 가르는 이유는 재사용 탐지 때문이다 — 옛 토큰이 살아 있으면
    탈취된 refresh 를 영원히 쓸 수 있다. 교체는 조건부 UPDATE 한 문장(원자적 CAS)이라
    "조회 후 검사" 사이의 창이 없다.

    만료 시각은 여기서 `now + ttl` 로 계산하지 않는다 — `RefreshToken.issue` 가 산정하고
    아래 클레임이 그 값을 **받아 쓴다**. 두 자리에서 각자 더하면 저장된 행과 서명된 토큰의
    `exp` 가 갈릴 수 있고, 그 순간 "언제까지 유효한가"의 기준이 두 벌이 된다.
    """
    # 호출측이 token_id_factory=None 을 넘겨도 안전하도록 uuid4 로 복구(기본 인자 우회 방어).
    token_id_factory = token_id_factory or uuid4
    access_claims = AccessTokenClaims(
        member_id=context.member.id,
        store_id=context.store.id,
        store_role=context.membership.store_role,
        expires_at=now + access_token_ttl,
    )
    # 저장소는 스칼라가 아니라 엔티티를 받는다. `id` 를 밖에서 넣는 것은 이 레포에서
    # 유일한 예외인데(다른 팩토리는 안에서 uuid7 을 만든다), 그 값이 아래 클레임의
    # `jti` 로 나가 저장된 행과 같아야 하기 때문이다 — 엔티티 docstring 이 근거다.
    token = RefreshToken.issue(
        id=token_id_factory(),
        member_id=context.member.id,
        now=now,
        ttl=refresh_token_ttl,
    )
    refresh_claims = RefreshTokenClaims(
        token_id=token.id,
        member_id=token.member_id,
        expires_at=token.expires_at,
    )
    if rotate_from is None:
        repository.issue(token)
    else:
        repository.rotate(rotate_from, token)
    return SessionTokens(
        access_token=token_issuer.issue_access_token(access_claims),
        refresh_token=token_issuer.issue_refresh_token(refresh_claims),
    )


# 발급 진입점 둘 — 부르는 쪽이 "매장 소속이 없을 수 있는가"에 따라 고른다.
#
#   grant_session   소속을 전제한다. 없으면 예외 (매장 가입 직후·개발용 발급·재발급)
#   grant_tokens    소속이 없을 수 있다. 그러면 가입 토큰 (소셜 로그인)
#
# 둘로 가른 이유: 전에는 union 하나만 있어서, 소속이 확실한 호출부 셋이 "여기 올 수 없다"는
# 죽은 분기를 각자 써야 했다. 갈래가 진짜로 필요한 곳은 소셜 로그인 하나뿐이다.
#
# 조회도 조립도 하지 않는다. context 는 부르는 쪽이 쥐어 주고, 결과를 어떤 모양에 담을지도
# 부르는 쪽이 정한다 — 여기서는 **무엇을 줄지 정하고 그것을 만드는 일**만 한다.
def grant_session(
    repository: AuthRepository,
    token_issuer: TokenIssuer,
    context: AuthMembershipContext | None,
    *,
    now: datetime,
    rotate_from: UUID | None = None,
    token_id_factory: Callable[[], UUID] | None = uuid4,
    access_token_ttl: timedelta = ACCESS_TOKEN_TTL,
    refresh_token_ttl: timedelta = REFRESH_TOKEN_TTL,
) -> SessionTokens:
    """세션 토큰쌍을 발급한다. 매장 소속이 없으면 예외 — 이 경로는 소속을 전제한다."""
    allowed = ensure_session_context_allowed(context)
    return _issue_session_token_pair(
        repository,
        token_issuer,
        allowed,
        now,
        token_id_factory,
        access_token_ttl,
        refresh_token_ttl,
        rotate_from=rotate_from,
    )


def grant_tokens(
    repository: AuthRepository,
    token_issuer: TokenIssuer,
    member_id: UUID,
    context: AuthMembershipContext | None,
    *,
    now: datetime,
    token_id_factory: Callable[[], UUID] | None = uuid4,
    access_token_ttl: timedelta = ACCESS_TOKEN_TTL,
    refresh_token_ttl: timedelta = REFRESH_TOKEN_TTL,
    join_store_token_ttl: timedelta = JOIN_STORE_TOKEN_TTL,
) -> TokenGrant:
    """이 회원에게 무엇을 줄지 정하고 발행한다 — 세션이냐, 매장 가입 유도냐.

    세션은 (회원, 매장, 역할) 삼중항이라 매장 소속 없이는 성립하지 않는다(`AccessTokenClaims`
    가 `store_id`·`store_role` 을 필수로 요구한다). 다만 "아직 소속이 없다"와 "소속이 잘못됐다"는
    다르다 — 전자는 가입하면 풀리므로 가입 토큰을 주고, 후자(정지·보관·비활성 매장)는 거부다.
    """
    if context is None:
        return StoreJoinToken(
            join_store_token=token_issuer.issue_join_store_token(
                JoinStoreTokenClaims(member_id=member_id, expires_at=now + join_store_token_ttl)
            )
        )
    return grant_session(
        repository,
        token_issuer,
        context,
        now=now,
        token_id_factory=token_id_factory,
        access_token_ttl=access_token_ttl,
        refresh_token_ttl=refresh_token_ttl,
    )
