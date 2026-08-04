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

⚠️ **트랜잭션은 열지 않는다**(`Service` 부품 §8 — *"남이 연 경계 안에서 돈다. 여는 자리는
위층이다"*). 2026-08-02~08-04 사이에는 여기서 `with unit_of_work:` 를 열었고, 그 한 줄이
증상 셋을 만들었다: `grant_session` docstring 의 *"트랜잭션을 이미 연 채로 부르지 마라"*
경고 · 같은 이유로 생긴 `..._in_transaction` 짝 · 유스케이스가 다른 유스케이스를 부르는 배선.
경계를 위층으로 올리니 셋 다 사라졌다.

**저장소를 주입받는 것 자체는 위반이 아니다** — 같은 §2 가 *"포트를 주입받아 호출해도
도메인이다"* 라고 명시한다. 층을 가르는 것은 **누가 경계를 여는가**이지 무엇을 부르는가가 아니다.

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
)
from app.core.ports.repositories.auth_repository import AuthRepository
from app.core.ports.external.auth_token import (
    AccessTokenClaims,
    JoinStoreTokenClaims,
    RefreshTokenClaims,
    TokenIssuer,
)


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


# now·token_id_factory·TTL 을 전부 인자로 받아 부작용(시간·랜덤)을 바깥에서 통제 →
# 테스트에서 결정적으로 재현 가능. 인프라는 포트를 통해서만 닿는다(어댑터/JWT 라이브러리 모름).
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

    ⚠️ **트랜잭션을 열지 않는다 — 남이 연 경계 안에서 돈다**(`Service` 부품 §8).
    "회원당 활성 토큰 1개"는 부분 유니크 `uq_refresh_tokens_active_member`
    (`WHERE revoked_at is null`)가 지는 DB 불변식이라, 선행 활성 토큰 폐기와 새 행 INSERT 가
    **같은 트랜잭션**에 있어야 한다 — 갈리면 "폐기만 되고 새 토큰은 없는" 로그아웃이 남는다.
    그 경계를 여는 것은 호출하는 유스케이스다.

    2026-08-04 전에는 여기서 `with unit_of_work:` 를 열었다. 도메인 서비스가 경계를 소유하니
    "이미 열린 채로 부르면 터진다"는 경고를 docstring 이 달고 다녔고, 같은 이유로
    `..._in_transaction` 짝이 생겼다. 경계를 위층으로 올리면 그 짝이 필요 없다.

    ⚠️ `find_all` 은 행을 안 잠근다 — 그 읽기와 아래 두 쓰기 사이에 남이 활성 토큰을 만들면
    `create` 가 부분 유니크에서 터진다. **이 판이 새로 연 창이 아니다**(구 원자 `issue` 의
    스윕 UPDATE 도 같은 경쟁에서 유니크 위반으로 끝났다). 지켜 주는 것은 DB 제약이고,
    이 블록이 지키는 것은 "반쪽 상태가 없다"는 것이다.

    Raises:
        AppException: 소속이 없거나 회원·소속·매장 상태가 세션을 열 수 없으면.
            "아직 소속이 없다"와 "소속이 잘못됐다"를 가르는 것은 호출부다 — 전자는
            `issue_join_store_token` 으로 간다.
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
    for prior in repository.find_all(member_id=allowed.member.id, revoked_at=None):
        repository.update(prior.id, lambda entity: entity.revoke(now=now))
    repository.create(token)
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
    """매장 가입 토큰 한 장. **저장하지 않는다** — 서명만 하고 끝이라 트랜잭션이 없다.

    세션은 (회원, 매장, 역할) 삼중항이라 매장 소속 없이는 성립하지 않는다
    (`AccessTokenClaims` 가 `store_id`·`store_role` 을 필수로 요구한다). 소속이 아직 없는
    회원에게 주는 것이 이 토큰이고, **소속이 잘못된**(정지·보관·비활성 매장) 회원은 거부다 —
    그 판정은 `issue_session_tokens` 안의 `ensure_session_context_allowed` 가 진다.

    둘 중 어느 것을 줄지 고르는 것은 **로그인 시나리오의 모양**이라 호출부(유스케이스)가 진다.
    2026-08-04 전에는 `grant_tokens` 가 그 갈래를 들고 있었는데 호출부가 하나뿐이라
    (소셜 로그인) 갈래를 그리로 올리고 걷었다.
    """
    return token_issuer.issue_join_store_token(
        JoinStoreTokenClaims(member_id=member_id, expires_at=now + join_store_token_ttl)
    )
