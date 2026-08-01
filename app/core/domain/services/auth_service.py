"""인증 도메인 서비스 — 세션을 열어도 되는지 판정하고, 회원에게 무엇을 발급할지 정한다.

**왜 발급까지 도메인인가.** "매장 소속이 없으면 세션 대신 매장 가입 토큰을 준다"는 사업 규칙이다.
전에는 이 부분이 application 에 있었고 근거는 "토큰은 도메인 어휘가 아니다"였는데, 그 논거가
헐거웠다 — 사업 규칙이냐 아니냐는 층을 가르는 기준이 아니다. 응용도 사업 규칙(절차)을 담는다.

기준을 다시 세우면 이렇게 갈린다.

    "소속 없으면 세션 불가"      어기면 store_id 없는 토큰이 생긴다 → 불변식
    "대신 가입 토큰을 준다"       어겨도 데이터는 멀쩡하다          → 절차

둘 다 사업 규칙이고 후자는 절차다. 그럼에도 도메인에 두는 이유는 **찾는 자리를 하나로 만들기
위해서다**(은수 결정, 2026-07-29) — "가입 토큰 규칙 어디 있어?"에 도메인만 열면 답이 나오게.

이 모듈은 포트(`AuthRepository`·`TokenIssuer`·`UnitOfWork`)를 부른다. 계약이 허용하는
방향이고(`domain.services → ports`, 의존성 역전), `savings_estimate_service` 에 전례가 있다.
인프라는 포트 뒤에 있으므로 여기서는 JWT 도 DB 도 모른다.

**트랜잭션 경계를 아는 것도 층 위반이 아니다.** `UnitOfWork` 는 포트 하나이고, 이 모듈이
아는 것은 "여기부터 여기까지가 한 덩어리"라는 의도뿐이다 — 그것이 SQL 트랜잭션인지는
어댑터가 안다(`ports/unit_of_work.py`). 2026-08-02 전에는 그 경계가 어댑터에만 있어서
"선행 토큰 폐기 + 새 행 INSERT" 라는 요구가 곧 "그 둘을 한 저장소 메서드(`issue`)에
넣어라"가 됐고, **조율이 트랜잭션을 따라 어댑터로 내려가 있었다.**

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
from app.core.ports.unit_of_work import UnitOfWork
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


# 세션 토큰쌍을 만들고 refresh 행을 남긴다 — `grant_session` 의 내부 단계.
# 흐름: ①access/refresh 클레임 구성(now+TTL 로 만료 산정) ②TokenIssuer 포트로 각 토큰 서명
#       ③선행 활성 토큰을 걷고 새 행을 남긴다(이후 회전·폐기 검증의 근거) ④두 토큰 반환.
# now·token_id_factory·TTL 을 전부 인자로 받아 부작용(시간·랜덤)을 바깥에서 통제 →
# 테스트에서 결정적으로 재현 가능. 인프라는 포트를 통해서만 닿는다(어댑터/JWT 라이브러리 모름).
def _issue_session_token_pair(
    repository: AuthRepository,
    token_issuer: TokenIssuer,
    unit_of_work: UnitOfWork,
    context: AuthMembershipContext,
    now: datetime,
    token_id_factory: Callable[[], UUID] | None = uuid4,
    access_token_ttl: timedelta = ACCESS_TOKEN_TTL,
    refresh_token_ttl: timedelta = REFRESH_TOKEN_TTL,
) -> SessionTokens:
    """access·refresh 토큰쌍을 발급하고 refresh 행을 남긴 뒤 돌려준다.

    **왜 여기서 트랜잭션을 여나.** "회원당 활성 토큰 1개"는 부분 유니크
    `uq_refresh_tokens_active_member`(`WHERE revoked_at is null`)가 지는 DB 불변식이다.
    그래서 선행 활성 토큰 폐기와 새 행 INSERT 가 같은 트랜잭션에 있어야 한다 — 갈리면
    "폐기만 되고 새 토큰은 없는" 로그아웃이 남는다. 전에는 그 묶음이 원자
    `AuthRepository.issue` 한 메서드였고, 트랜잭션 경계가 어댑터에만 있었기 때문에 조율까지
    거기로 내려가 있었다. `UnitOfWork` 가 경계를 포트로 올리면서 조율이 제자리로 왔다.

    발급 흐름(소셜 로그인·매장 합류·개발용 발급)이 이 함수를 나눠 쓴다. 각 usecase 가
    자기 자리에서 `with uow:` 를 열면 그중 어느 하나만 빠뜨려도 두 문장이 조용히 다른
    트랜잭션이 되므로, 여는 자리를 여기 하나로 둔다.

    선행 토큰을 **걷는 술어가 `find_all(revoked_at=None)` 이다** — 그 필터 조합이 위 부분
    유니크의 `WHERE` 절과 글자 그대로 같아 결과는 0 아니면 1이다(포트 docstring). 만료
    여부는 안 본다: 만료된 활성 행도 그 인덱스 슬롯을 차지한다.

    ⚠️ **`find_all` 은 이 트랜잭션에 합류하지만 잠그지는 않는다**(2026-08-02 정정).
    전에 이 자리에 *"읽기는 이 트랜잭션에 합류하지 않는다"* 고 적혀 있었는데, 그 문장이
    말하던 대가는 둘이었고 하나만 참이었다:
      · 커넥션 — **거짓이 됐다.** 별도 세션이면 UoW 가 커넥션을 쥔 채 두 번째를 잡아
        요청 하나가 둘을 동시에 쥔다. 그래서 그 슬롯은 `read_tx()` 로 합류한다
        (`postgres_auth_repository.find_all` docstring).
      · 경쟁 창 — **그대로 참이다.** 합류해도 이 읽기는 행을 안 잠그므로 `find_all` 과
        아래 두 쓰기 사이는 열려 있다: 그 사이 남이 활성 토큰을 만들면 `create` 가 부분
        유니크에서 터진다. **그 창은 이 판이 새로 연 것이 아니다** — 구 원자 `issue` 의
        스윕 UPDATE 도 같은 경쟁에서 유니크 위반으로 끝났다. 지켜 주는 것은 그때나 지금이나
        DB 제약이고, 이 블록이 새로 지키는 것은 "폐기만 커밋되고 새 행은 없는" 반쪽 상태가
        없다는 것이다.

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
    # 예외인 자리인데(다른 팩토리는 안에서 uuid7 을 만든다), 그 값이 아래 클레임의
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
    with unit_of_work:
        for prior in repository.find_all(member_id=context.member.id, revoked_at=None):
            # 폐기 판정은 엔티티가 진다 — 여기서 `revoked_at` 을 대입하면 U 의 통짜
            # UPDATE 가 그 값을 그대로 굳힌다. `revoke` 는 조용히 멱등이라, 필터와 이 락
            # 사이에서 남이 먼저 폐기했어도 새 로그인을 막지 않는다.
            repository.update(prior.id, lambda entity: entity.revoke(now=now))
        repository.create(token)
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
    unit_of_work: UnitOfWork,
    context: AuthMembershipContext | None,
    *,
    now: datetime,
    token_id_factory: Callable[[], UUID] | None = uuid4,
    access_token_ttl: timedelta = ACCESS_TOKEN_TTL,
    refresh_token_ttl: timedelta = REFRESH_TOKEN_TTL,
) -> SessionTokens:
    """세션 토큰쌍을 발급한다. 매장 소속이 없으면 예외 — 이 경로는 소속을 전제한다.

    ⚠️ **트랜잭션을 이미 연 채로 부르지 마라.** 안에서 `UnitOfWork` 를 열고, 그 포트는
    중첩을 `RuntimeError` 로 거절한다(`ports/unit_of_work.py`). 호출부를 세는 명령:
    `grep -rn "grant_session(" app --include=*.py`
    — 그 출력의 호출부가 `with …unit_of_work:` 안에 있으면 그 자리가 즉시 터진다.
    """
    allowed = ensure_session_context_allowed(context)
    return _issue_session_token_pair(
        repository,
        token_issuer,
        unit_of_work,
        allowed,
        now,
        token_id_factory,
        access_token_ttl,
        refresh_token_ttl,
    )


def grant_tokens(
    repository: AuthRepository,
    token_issuer: TokenIssuer,
    unit_of_work: UnitOfWork,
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
        unit_of_work,
        context,
        now=now,
        token_id_factory=token_id_factory,
        access_token_ttl=access_token_ttl,
        refresh_token_ttl=refresh_token_ttl,
    )
