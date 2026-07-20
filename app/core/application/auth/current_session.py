#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case (인증 세션 조립·발급의 공용 조각)   [폴더: application/auth]
# 왜 이 레이어인가: 로그인/토큰재발급 유스케이스가 공유하는 조율 로직을 모아둔다.
#   ensure_*/build_current_session 는 도메인 규칙(회원·멤버십·매장 상태 검증)을 코드화하고,
#   issue_session_token_pair 는 AuthRepository·TokenIssuer '포트'를 직접 호출해 토큰쌍 발급을 조율한다.
#   자기 인프라(DB/JWT 라이브러리)는 몰라도 되고 포트를 통해서만 바깥과 닿는 전형적 조정자 역할.
# 의존 규칙: application → ports·domain 만 참조. adapters·fastapi·sqlalchemy 직접 import 금지, 도메인/인프라 안쪽으로만 화살표.
# 경계 점검: ✅ import는 app.common.error(크로스커팅)와 app.core.ports.* (계약)뿐 —
#   repository.create_refresh_token / token_issuer.issue_*(...) 모두 포트 인터페이스 경유로 호출하고
#   구체 어댑터·ORM·프레임워크를 전혀 참조하지 않는다. now/token_id_factory 도 인자 주입이라 부작용을 바깥에서 통제.
#═══════════════════════════════════════════════════════
"""인증 세션 조립·토큰 발급 유스케이스의 공용 헬퍼 모음.

목적: 로그인·세션 재발급 등 auth 유스케이스가 공통으로 쓰는 검증/조립/발급 조각을 제공한다.
핵심 책임:
  - 회원/멤버십/매장 상태 게이트(ensure_*)로 세션 허용 여부를 판정.
  - AuthMembershipContext → CurrentSession / auth/me 응답 dict 로 변환.
  - AuthRepository·TokenIssuer 포트를 조율해 access/refresh 토큰쌍을 발급하고 refresh 토큰을 저장.
주요 협력자: ports.auth_repository(AuthMember/AuthMembershipContext/AuthRepository),
  ports.auth_token(AccessTokenClaims/RefreshTokenClaims/TokenIssuer), common.error(AppException/AuthErrorCode).
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from app.common.error import AppException, AuthErrorCode
from app.core.ports.auth_repository import AuthMember, AuthMembershipContext, AuthRepository
from app.core.ports.auth_token import AccessTokenClaims, RefreshTokenClaims, TokenIssuer


ACCESS_TOKEN_TTL = timedelta(minutes=15)
REFRESH_TOKEN_TTL = timedelta(days=60)
JOIN_STORE_TOKEN_TTL = timedelta(minutes=10)


# 인증된 요청자의 신원 컨텍스트(회원·매장·역할)를 담는 값객체.
# 라우터가 Depends(get_current_session)로 만들어 유스케이스에 넘기며, 이후 코드는
# 이 객체 하나로 "지금 요청한 사람이 누구/어느 매장/무슨 역할"을 안다.
# dict 를 상속하는 이유는 auth/me 응답 페이로드(auth_me_data)를 그대로 담아
# session[...] 처럼 매핑으로도 쓰고, session.member_id 처럼 속성으로도 쓰기 위함.
# (주의: 이 이중 인터페이스는 타입 불명확성의 원인 — 추후 frozen dataclass 로 분리 검토)
class CurrentSession(dict):
    # dict 상속: auth/me 페이로드를 그대로 담으면서 member_id 등 속성 접근도 열어두기 위함.
    def __init__(
        self,
        member_id: str,
        store_id: str,
        store_role: str,
        auth_me_data: dict | None = None,
    ):
        super().__init__(auth_me_data or {})
        self.member_id = member_id
        self.store_id = store_id
        self.store_role = store_role


# 현재 UTC 시각을 반환하는 얇은 래퍼.
# 유스케이스가 datetime.now 를 직접 부르지 않고 이걸 거치게 해서, 테스트에서
# 시각을 고정(monkeypatch)하거나 now 를 인자로 주입할 여지를 남긴다.
def utc_now() -> datetime:
    return datetime.now(UTC)


# 주입돼야 할 선택적 의존(포트/구현)이 아직 배선 안 됐을 때 조기 차단하는 가드.
# None 이 하나라도 있으면 나중에 AttributeError(500) 로 터지는 대신, 여기서
# 명시적 인증오류(AUTH_NOT_IMPLEMENTED)로 끊어 원인을 분명히 한다.
def require_dependencies(*dependencies: object | None) -> None:
    # 선택적으로 주입되는 포트/구현이 미배선일 때 500 대신 명시적 인증오류로 조기 차단.
    if any(dependency is None for dependency in dependencies):
        raise AppException(AuthErrorCode.AUTH_NOT_IMPLEMENTED)


# 회원 개인 수준의 세션 허용 게이트.
# 계정이 active 가 아니거나 탈퇴 흔적(withdrawn_at)이 있으면 세션 발급 자체를 막는다.
# (멤버십·매장 수준 검사는 아래 ensure_session_context_allowed 가 담당 — 책임 분리)
def ensure_member_allowed(member: AuthMember) -> None:
    # active 아니거나 탈퇴 흔적(withdrawn_at) 있으면 세션 자체를 불허.
    if member.status != "active" or member.withdrawn_at is not None:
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
    # 토큰이 발급된 뒤 매장/역할이 바뀌었을 수 있으므로, 클레임과 현재 컨텍스트 불일치 시 무효 처리.
    if claims.store_id != context.store.id or claims.store_role != context.membership.store_role:
        raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)


# 멤버십 컨텍스트를 auth/me 응답용 dict(회원·매장·멤버십 3블록)로 직렬화한다.
# 프론트가 로그인 직후 사용자·매장 정보를 한 번에 받도록 하는 화면용 페이로드이며,
# null 대신 빈 문자열로 정규화해 프론트가 방어코드 없이 바로 렌더할 수 있게 한다.
def auth_me_data(context: AuthMembershipContext) -> dict:
    # None 을 빈 문자열로 정규화 — 프론트 auth/me 응답이 null 대신 안전한 기본값을 받도록.
    return {
        "member": {
            "id": str(context.member.id),
            "email": context.member.email or "",
            "display_name": context.member.name or "",
            "provider": context.member.oauth_provider,
        },
        "store": {
            "id": str(context.store.id),
            "name": context.store.name,
            "address": context.store.address,
        },
        "membership": {
            "role": context.membership.store_role,
            "status": context.membership.status,
        },
    }


# 멤버십 컨텍스트로부터 CurrentSession 값객체를 조립하는 팩토리.
# 신원 필드(member_id/store_id/store_role)와 화면용 auth_me_data 를 한데 묶어,
# 이후 유스케이스·라우터가 CurrentSession 하나만 들고 다니면 되게 만든다.
def build_current_session(context: AuthMembershipContext) -> CurrentSession:
    return CurrentSession(
        member_id=str(context.member.id),
        store_id=str(context.store.id),
        store_role=context.membership.store_role,
        auth_me_data=auth_me_data(context),
    )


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
