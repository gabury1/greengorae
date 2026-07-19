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


def utc_now() -> datetime:
    return datetime.now(UTC)


def require_dependencies(*dependencies: object | None) -> None:
    # 선택적으로 주입되는 포트/구현이 미배선일 때 500 대신 명시적 인증오류로 조기 차단.
    if any(dependency is None for dependency in dependencies):
        raise AppException(AuthErrorCode.AUTH_NOT_IMPLEMENTED)


def ensure_member_allowed(member: AuthMember) -> None:
    # active 아니거나 탈퇴 흔적(withdrawn_at) 있으면 세션 자체를 불허.
    if member.status != "active" or member.withdrawn_at is not None:
        raise AppException(AuthErrorCode.AUTH_MEMBER_NOT_ALLOWED)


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


def ensure_access_claim_matches_context(
    claims: AccessTokenClaims,
    context: AuthMembershipContext,
) -> None:
    # 토큰이 발급된 뒤 매장/역할이 바뀌었을 수 있으므로, 클레임과 현재 컨텍스트 불일치 시 무효 처리.
    if claims.store_id != context.store.id or claims.store_role != context.membership.store_role:
        raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)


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


def build_current_session(context: AuthMembershipContext) -> CurrentSession:
    return CurrentSession(
        member_id=str(context.member.id),
        store_id=str(context.store.id),
        store_role=context.membership.store_role,
        auth_me_data=auth_me_data(context),
    )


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
