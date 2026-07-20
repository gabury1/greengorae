#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · 헬퍼 (세션 토큰쌍 발급 조율 + 토큰 TTL 정책)   [폴더: application/auth/helpers]
# 왜 이 레이어인가: 로그인·세션 재발급 유스케이스가 공통으로 쓰는 "access/refresh 토큰쌍 발급"
#   조율 로직과 그 토큰들의 수명(TTL) 정책 상수를 한곳에 담는다. access/refresh 클레임을
#   구성해 TokenIssuer 포트로 서명하고, refresh 토큰 id 를 AuthRepository 포트에 저장할 뿐 —
#   자기 인프라(DB/JWT 라이브러리)는 모른다. now·token_id_factory·TTL 을 인자로 받아
#   부작용(시간·랜덤)을 바깥에서 통제하는 순수 조정자.
# 의존 규칙: application → ports·domain 만 참조. adapters·fastapi·sqlalchemy 직접 import 금지, 안쪽으로만 화살표.
# 경계 점검: ✅ 바깥과의 접촉은 포트 인터페이스(AuthRepository.create_refresh_token·TokenIssuer.issue_*)로만 —
#   구체 어댑터·ORM·프레임워크 참조 0. TTL 상수는 이 파일이 소유(발급의 진짜 주인).
#═══════════════════════════════════════════════════════
"""세션 토큰쌍(access/refresh) 발급 헬퍼 + 토큰 TTL 정책 상수.

목적: 로그인·세션 재발급 유스케이스가 공유하는 토큰쌍 발급 조율 로직과 토큰 수명 정책을 전담한다.
핵심 책임:
  - ACCESS/REFRESH/JOIN_STORE 토큰의 만료 정책(TTL)을 상수로 고정.
  - now+TTL 로 access/refresh 클레임을 구성하고 TokenIssuer 포트로 각 토큰을 서명.
  - refresh 토큰 id 를 AuthRepository 에 저장(이후 회전·폐기 검증의 근거).
주요 협력자: ports.auth_repository(AuthMembershipContext/AuthRepository),
  ports.auth_token(AccessTokenClaims/RefreshTokenClaims/TokenIssuer).
"""

from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from app.core.ports.auth_repository import AuthMembershipContext, AuthRepository
from app.core.ports.auth_token import AccessTokenClaims, RefreshTokenClaims, TokenIssuer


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
