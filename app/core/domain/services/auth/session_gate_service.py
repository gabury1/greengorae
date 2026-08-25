"""domain · Service — 세션을 열어도 되는지 **판정만** 한다.

목적: 회원·소속·매장 상태로 세션 허용을 가른다.
핵심 책임: 게이트 셋. 통과하면 그대로 두고, 아니면 도메인 예외로 거절한다.
경계: **포트를 안 쓴다.** 조회도 저장도 하지 않고 넘겨받은 값만 본다. 포트를 들이면 발급
      경로가 이미 읽은 컨텍스트를 한 번 더 읽는다.
주요 협력자: 없음. 값과 어휘만 본다.

발급(부작용)은 짝인 `session_token_service.SessionTokenService` 가 진다 — 판정과 발급은
성질이 달라 파일을 가른다. 하나는 "되나?"를 답하고 하나는 "만들어 낸다".
"""

from app.common.error import AppException, AuthErrorCode
from app.core.domain.models.member.enums.membership_status import MembershipStatus
from app.core.domain.models.member.member import Member, is_usable_state
from app.core.ports.contracts.session import SessionContextView, SessionMemberView
from app.core.ports.external.auth_token import AccessTokenClaims


class SessionGateService:
    """세션을 열어도 되는가의 판정을 진다 — 조회도 저장도 하지 않는다."""

    def ensure_member_allowed(self, member: SessionMemberView | Member) -> None:
        """회원 개인 수준의 게이트 — 계정이 못 쓰는 상태면 세션 발급 자체를 막는다.

        소속·매장 수준은 `ensure_session_context_allowed` 가 본다.
        """
        if not is_usable_state(member.status, member.withdrawn_at):
            raise AppException(AuthErrorCode.MEMBER_NOT_ALLOWED)

    def ensure_session_context_allowed(
        self,
        context: SessionContextView | None,
        *,
        require_active_store: bool = True,
    ) -> SessionContextView:
        """회원+매장+소속을 한 번에 보는 종합 게이트. 통과하면 그 컨텍스트를 그대로 돌려준다.

        검증과 반환을 겸하는 이유는 호출부가 통과한 값을 바로 이어 쓰기 때문이다 — 다시
        꺼내면 `None` 검사가 한 벌 더 생긴다.

        Args:
            context: 없으면(소속 없음) 거절이다. "아직 소속이 없다"를 가입 유도로 다루는 것은
                호출부 몫이고, 여기서는 세션을 못 연다는 사실만 말한다.
            require_active_store: `False` 면 매장 상태만 건너뛴다 — 연결키 소비처럼 매장이
                아직 준비 중일 때 도는 흐름이 있다.
        Raises:
            AppException: 소속이 없거나 비활성이면 `AUTH_MEMBERSHIP_NOT_FOUND`,
                매장이 쓸 수 없는 상태면 `STORE_NOT_ACTIVE`.
        """
        if context is None:
            raise AppException(AuthErrorCode.AUTH_MEMBERSHIP_NOT_FOUND)
        self.ensure_member_allowed(context.member)
        if context.membership.status is not MembershipStatus.ACTIVE:
            raise AppException(AuthErrorCode.AUTH_MEMBERSHIP_NOT_FOUND)
        # 조건의 정본은 `StoreStatus.is_connectable` 이다 — 연결 키가 ONBOARDING 매장에서
        # 발급·소비되므로 세션도 거기까지 열린다.
        if require_active_store and not context.store.status.is_connectable:
            raise AppException(AuthErrorCode.STORE_NOT_ACTIVE)
        return context

    def ensure_access_claim_matches_context(
        self,
        claims: AccessTokenClaims,
        context: SessionContextView,
    ) -> None:
        """토큰이 든 매장·역할이 **지금**과 같은지 본다.

        토큰은 과거에 서명됐고 그 사이 소속이 옮겨지거나 역할이 내려갔을 수 있다 — 안 보면
        옛 권한으로 계속 들어온다.
        """
        if claims.store_id != context.store.id or claims.store_role != context.membership.store_role:
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)
