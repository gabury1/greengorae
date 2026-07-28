"""로그인·세션 발급·토큰 검증이 공유하는 인증 허용 판정 규칙을 담은 도메인 서비스."""

from app.core.domain.models.member.member import is_usable_state
from app.common.error import AppException, AuthErrorCode
from app.core.domain.models.auth.read_models import AuthMember, AuthMembershipContext
from app.core.ports.contracts.token import AccessTokenClaims


# 소셜 로그인 회원의 기본 표시 이름 — provider가 이름을 안 주면 이 값으로 채운다(사업 결정).
DEFAULT_MEMBER_NAME = "사용자"


# 이메일 정규화 규칙 — 같은 이메일 판정(pending 계정 매칭)의 기준.
# 앞뒤 공백 제거 + 소문자화. None(이메일 미제공)은 그대로 None.
def normalize_email(email: str | None) -> str | None:
    return email.strip().lower() if email else None


# pending 계정 claim(흡수) 허용 판정.
# 남이 미리 만들어 둔 pending 계정을 이 소셜 신원으로 넘겨받으려면, 이메일이
# provider에서 '검증됨'이고 실제 이메일 값이 있어야 한다(미검증 이메일로 타인
# pending 을 탈취하는 것을 막는 보안 게이트).
def can_claim_pending(*, email_verified: bool, email_normalized: str | None) -> bool:
    # TODO(claim 철거): 이 판정이 여는 동작("모바일 소셜 로그인이 대시보드가 만든 pending
    #   계정을 자동으로 이어받는다")은 제품에서 결정된 적이 없다. 근거·실측·철거 범위는
    #   `postgres_member_repository.find_or_create_member_by_oauth` 의 TODO 참조.
    return bool(email_verified and email_normalized)


# provider가 표시 이름을 안 준 경우 기본 이름으로 대체.
def resolve_member_name(name: str | None) -> str:
    return name or DEFAULT_MEMBER_NAME


# 회원 개인 수준의 세션 허용 게이트.
# 계정이 active 가 아니거나 탈퇴 흔적(withdrawn_at)이 있으면 세션 발급 자체를 막는다.
# (멤버십·매장 수준 검사는 아래 ensure_session_context_allowed 가 담당 — 책임 분리)
def ensure_member_allowed(member: AuthMember) -> None:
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
