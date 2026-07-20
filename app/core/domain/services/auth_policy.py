#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Service (인증 정책 판정)   [폴더: app/core/domain/services]
# 왜 이 레이어인가: "이 회원/세션이 허용되는가"의 사업 규칙을 코드화한다. 기술(DB/토큰
#   라이브러리)이 뭐든 안 바뀌는 순수 판정 — active 회원인가, 멤버십이 살아있나, 매장
#   상태가 세션을 허용하나, 토큰 권한이 현재와 일치하나. 부작용 0(값 받아 판정만, I/O 없음).
#   원래 application/auth/current_session.py 에 묻혀 있던 도메인 규칙을 제자리로 옮긴 것.
# 의존 규칙: domain → ports(계약 타입)·common(에러)만. 어댑터/프레임워크/인프라 참조 0.
# 경계 점검: ✅ import는 app.common.error(에러 taxonomy — 이 레포 확립 관례)와 포트가
#   정의한 값객체(AuthMember/AuthMembershipContext/AccessTokenClaims)뿐. I/O·프레임워크 0.
#═══════════════════════════════════════════════════════
"""인증 정책 도메인 서비스.

목적: 로그인·세션 발급·토큰 검증 흐름이 공유하는 '허용 여부' 판정 규칙을 도메인에 둔다.
핵심 책임:
  - ensure_member_allowed: 회원 개인 수준 허용(active·미탈퇴).
  - ensure_session_context_allowed: 멤버십 컨텍스트 종합 게이트(회원·멤버십·매장 상태).
  - ensure_access_claim_matches_context: 발급된 토큰 권한이 현재 컨텍스트와 일치하는지.
주요 협력자: ports.auth_repository(AuthMember/AuthMembershipContext),
  ports.auth_token(AccessTokenClaims), common.error(AppException/AuthErrorCode).
"""

from app.common.error import AppException, AuthErrorCode
from app.core.ports.auth_repository import AuthMember, AuthMembershipContext
from app.core.ports.auth_token import AccessTokenClaims


# 회원 개인 수준의 세션 허용 게이트.
# 계정이 active 가 아니거나 탈퇴 흔적(withdrawn_at)이 있으면 세션 발급 자체를 막는다.
# (멤버십·매장 수준 검사는 아래 ensure_session_context_allowed 가 담당 — 책임 분리)
def ensure_member_allowed(member: AuthMember) -> None:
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
    if claims.store_id != context.store.id or claims.store_role != context.membership.store_role:
        raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)
