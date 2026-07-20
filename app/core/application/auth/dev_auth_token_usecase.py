#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/auth]
# 왜 이 레이어인가: 개발용 토큰 발급이라는 하나의 유스케이스를 조율한다. 자기 비즈니스 규칙은
#   갖지 않고, 요청 조합에 따라 어떤 멤버십 조회 포트를 부를지 분기한 뒤 세션 규칙 헬퍼
#   (ensure_session_context_allowed / issue_session_token_pair)에 판정과 발급을 위임한다.
#   I/O는 전부 AuthRepository·TokenIssuer 포트 경유 — driving측과 도메인 사이의 조정자.
# 의존 규칙: application → (ports · domain · common)만. adapters/fastapi/sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import는 app.common.error(크로스커팅), app.core.application.auth.current_session(같은
#   레이어 헬퍼), app.core.ports.*(계약)뿐. 구체 어댑터·프레임워크·DB 직접 참조 없음. repository·
#   token_issuer 모두 포트 타입 힌트로 주입받아 구체클래스 우회 없음. 의존 방향 준수.
#═══════════════════════════════════════════════════════
"""DEVELOPMENT TEST ONLY.

Remove this module and its route/container wiring before production deployment.

목적: 개발/테스트 환경에서 임의 멤버십에 대한 세션 토큰쌍(access/refresh)을 발급하는 유스케이스.
핵심책임:
  - enabled 플래그로 개발 토큰 발급 자체를 게이트(운영에서 꺼짐 보장).
  - 요청의 member_id/store_id 조합에 따라 멤버십 컨텍스트 확보 경로를 분기.
  - 세션 허용 판정·토큰쌍 발급은 current_session 헬퍼에 위임하고 결과를 dict로 포장.
주요 협력자: AuthRepository·TokenIssuer 포트(주입), current_session 세션 규칙 헬퍼,
  AppException/AuthErrorCode(공통 에러).
"""

from app.common.clock import utc_now
from app.common.error import AppException, AuthErrorCode
from app.core.application.auth.helpers.token_issuing import (
    ACCESS_TOKEN_TTL,
    REFRESH_TOKEN_TTL,
    issue_session_token_pair,
)
from app.core.domain.services.auth_policy import (
    ensure_session_context_allowed,
)
from app.core.ports.auth_repository import AuthRepository
from app.core.ports.auth_token import TokenIssuer


class DevAuthTokenUsecase:
    def __init__(
        self,
        auth_repository: AuthRepository,
        token_issuer: TokenIssuer,
        *,
        enabled: bool = False,
        # clock/token_id_factory/ttl을 인자로 주입 — 시간·랜덤 같은 부작용을 밖에서 통제해
        # 테스트 결정성을 확보(순수 조율자로 유지).
        clock=utc_now,
        token_id_factory=None,
        access_token_ttl=ACCESS_TOKEN_TTL,
        refresh_token_ttl=REFRESH_TOKEN_TTL,
    ):
        """개발 토큰 발급에 필요한 포트(저장소·토큰 발급기)와 enabled 게이트·시간·TTL 값을 주입받아 보관한다."""
        self.auth_repository = auth_repository
        self.token_issuer = token_issuer
        self.enabled = enabled
        self.clock = clock
        self.token_id_factory = token_id_factory
        self.access_token_ttl = access_token_ttl
        self.refresh_token_ttl = refresh_token_ttl

    # req 는 원시값으로 받는다(HTTP DTO 를 모른다) — 라우터가 request.member_id/store_id 를
    # 풀어서 넘긴다. 덕분에 이 usecase 는 HTTP 외 채널(테스트/CLI)에서도 그대로 호출 가능.
    def execute(self, member_id=None, store_id=None):
        """요청 조합으로 멤버십 컨텍스트를 확보해 개발용 세션 토큰쌍을 발급한다(비활성 시 거부)."""
        # 운영 안전장치: 명시적으로 켜지 않으면 개발 토큰 발급 경로를 차단.
        if not self.enabled:
            raise AppException(AuthErrorCode.AUTH_DEV_TOKEN_DISABLED)

        # 멤버십 컨텍스트 확보 분기:
        #  - 둘 다 없으면: 개발용 기본 멤버십을 만들어/찾아 사용(편의 경로).
        #  - 하나만 있으면: 반쪽짜리 지정은 모호하므로 토큰 무효로 거절.
        #  - 둘 다 있으면: 지정한 member/store의 활성 멤버십을 조회.
        if member_id is None and store_id is None:
            context = self.auth_repository.ensure_dev_membership_context()
        elif member_id is None or store_id is None:
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)
        else:
            context = self.auth_repository.find_active_membership_context_by_member_id_and_store_id(
                member_id,
                store_id,
            )
        context = ensure_session_context_allowed(context)
        access_token, refresh_token = issue_session_token_pair(
            self.auth_repository,
            self.token_issuer,
            context,
            self.clock(),
            self.token_id_factory,
            self.access_token_ttl,
            self.refresh_token_ttl,
        )
        return {
            "member_id": str(context.member.id),
            "store_id": str(context.store.id),
            "store_role": context.membership.store_role,
            "membership_status": context.membership.status,
            "access_token": access_token,
            "refresh_token": refresh_token,
        }
