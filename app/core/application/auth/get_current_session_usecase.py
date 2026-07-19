#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/auth]
# 왜 이 레이어인가: "액세스 토큰으로 현재 세션 조회"라는 하나의 유스케이스를 조율한다.
#   TokenVerifier(토큰 검증)·AuthRepository(멤버십 컨텍스트 조회) 두 포트와,
#   current_session의 순수 판정/조립 함수(허용 검사·클레임 매칭·세션 빌드)를 순서대로 엮을 뿐,
#   자기 비즈니스 규칙도 직접 I/O도 갖지 않는다. 실제 검증/조회는 전부 포트 구현체가 한다.
# 의존 규칙: application → ports·domain 만. adapters·fastapi·sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import는 ports(auth_repository·auth_token 계약)와 같은 application 계층의
#   current_session 협력 함수뿐. 구체 어댑터/프레임워크 참조 없음, 의존성은 생성자 주입(포트 타입)으로만 받는다.
#═══════════════════════════════════════════════════════
"""현재 세션 조회 유스케이스.

목적: 액세스 토큰 한 장을 받아 유효한 현재 로그인 세션을 복원한다.
핵심 책임:
  - 주입된 두 포트(토큰 검증기·인증 저장소)의 존재를 보장한 뒤 호출을 조율.
  - 토큰→클레임 검증, 멤버십 컨텍스트 조회·허용성 검사, 클레임과 컨텍스트 일치 확인,
    최종 CurrentSession 조립까지의 순서를 규정(각 단계 판정 로직 자체는 위임).
주요 협력자:
  - 포트: TokenVerifier(access token 검증), AuthRepository(멤버십 컨텍스트 조회).
  - 도메인/헬퍼: current_session의 require_dependencies·ensure_*·build_current_session.
"""

from app.core.application.auth.current_session import (
    build_current_session,
    ensure_access_claim_matches_context,
    ensure_session_context_allowed,
    require_dependencies,
)
from app.core.ports.auth_repository import AuthRepository
from app.core.ports.auth_token import TokenVerifier


class GetCurrentSessionUsecase:
    def __init__(
        self,
        repository: AuthRepository | None = None,
        token_verifier: TokenVerifier | None = None,
    ):
        # 포트는 선택적으로 주입(테스트/부분배선 편의). 실제 사용 전 execute에서 존재를 강제한다.
        self.repository = repository
        self.token_verifier = token_verifier

    def execute(self, access_token: str, *, allow_inactive_store: bool = False):
        # 미주입 상태로 진입하면 즉시 실패시켜 아래 단계의 모호한 AttributeError를 예방.
        require_dependencies(self.repository, self.token_verifier)

        claims = self.token_verifier.verify_access_token(access_token)
        context = ensure_session_context_allowed(
            self.repository.find_active_membership_context_by_member_id_and_store_id(
                claims.member_id,
                claims.store_id,
            ),
            # allow_inactive_store=True면 비활성 매장도 통과(관리/특수 흐름). 기본은 활성 매장만 허용.
            require_active_store=not allow_inactive_store,
        )
        # 토큰이 지목한 주체와 조회된 컨텍스트가 어긋나면(토큰 재사용·불일치) 차단.
        ensure_access_claim_matches_context(claims, context)
        return build_current_session(context)
