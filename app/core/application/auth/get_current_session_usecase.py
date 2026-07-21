"""액세스 토큰으로 현재 로그인 세션(CurrentSession)을 복원하는 유스케이스."""

from app.core.application.auth.helpers.session_builder import build_current_session
from app.core.domain.services.auth_service import (
    ensure_session_context_allowed,
    ensure_access_claim_matches_context,
)
from app.core.ports.repositories.auth_repository import AuthRepository
from app.core.ports.external.auth_token import TokenVerifier


class GetCurrentSessionUsecase:
    def __init__(
        self,
        auth_repository: AuthRepository,
        token_verifier: TokenVerifier,
    ):
        """세션 조회에 필요한 저장소·토큰 검증기 포트를 주입받아 보관한다."""
        # 포트는 선택적으로 주입(테스트/부분배선 편의). 실제 사용 전 execute에서 존재를 강제한다.
        self.auth_repository = auth_repository
        self.token_verifier = token_verifier

    def execute(self, access_token: str, *, allow_inactive_store: bool = False):
        """액세스 토큰을 검증해 현재 로그인 세션(CurrentSession)을 복원한다."""
        claims = self.token_verifier.verify_access_token(access_token)
        context = ensure_session_context_allowed(
            self.auth_repository.find_active_membership_context_by_member_id_and_store_id(
                claims.member_id,
                claims.store_id,
            ),
            # allow_inactive_store=True면 비활성 매장도 통과(관리/특수 흐름). 기본은 활성 매장만 허용.
            require_active_store=not allow_inactive_store,
        )
        # 토큰이 지목한 주체와 조회된 컨텍스트가 어긋나면(토큰 재사용·불일치) 차단.
        ensure_access_claim_matches_context(claims, context)
        return build_current_session(context)
