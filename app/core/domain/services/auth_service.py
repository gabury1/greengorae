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
밖으로 나가는 결과 타입(`SessionIssued`/`StoreJoinRequired`)은 남는다 — 그 둘이 갈려 있어야
"매장 없는 결과"에 없는 값(`membership_status="none"`)을 지어내지 않는다.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from app.core.domain.models.member.member import Member, is_usable_state
from app.common.error import AppException, AuthErrorCode
from app.core.domain.models.auth.read_models import AuthMember, AuthMembershipContext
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

    # 매장 소속이 없으면 세션이 성립하지 않는다 — `AccessTokenClaims` 가 store_id·store_role 을
    # 필수로 요구한다. 오류가 아니라 가입이 선행되어야 하는 단계라, 예외 대신 가입 토큰을 준다.
    # (소속이 **있는데** 쓸 수 없는 경우는 아래 ensure_session_context_allowed 가 예외로 접는다.)
    if context is None:
        return StoreJoinRequired(
            member_id=member_id,
            join_store_token=token_issuer.issue_join_store_token(
                JoinStoreTokenClaims(member_id=member_id, expires_at=now + join_store_token_ttl)
            ),
        )

    allowed = ensure_session_context_allowed(context)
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
