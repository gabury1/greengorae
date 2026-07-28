"""로그인·세션 발급·토큰 검증이 공유하는 인증 허용 판정 규칙을 담은 도메인 서비스."""

from app.core.domain.models.member.member import Member, is_usable_state
from app.common.error import AppException, AuthErrorCode
from app.core.domain.models.auth.read_models import AuthMember, AuthMembershipContext
from app.core.domain.models.auth.values.session_access import (
    NeedsStoreJoin,
    SessionAccess,
    SessionAllowed,
)
from app.core.ports.contracts.token import AccessTokenClaims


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


# 세션을 열 수 있는가에 대한 단일 판정 — "아직 소속이 없다"와 "소속이 잘못됐다"를 가른다.
# `ensure_session_context_allowed` 는 둘 다 예외로 접기 때문에, 소속이 없는 회원을 가입
# 플로우로 보내야 하는 경로가 도메인을 우회해 자기 분기를 만들고 있었다. 그 갈래를 여기로 모은다.
def decide_session_access(
    context: AuthMembershipContext | None,
    *,
    require_active_store: bool = True,
) -> SessionAccess:
    """세션을 열 수 있으면 SessionAllowed, 아직 매장 소속이 없으면 NeedsStoreJoin.

    소속이 **있는데 쓸 수 없는** 경우(회원 정지·멤버십 보관·매장 비활성)는 그대로 예외다 —
    가입해서 풀리는 문제가 아니라 거부해야 하는 상태이기 때문이다.
    """
    if context is None:
        return NeedsStoreJoin()
    return SessionAllowed(
        ensure_session_context_allowed(context, require_active_store=require_active_store)
    )
