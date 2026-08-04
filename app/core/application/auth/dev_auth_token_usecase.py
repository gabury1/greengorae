"""DEVELOPMENT TEST ONLY. 개발/테스트 환경에서 임의 멤버십에 세션 토큰쌍(access/refresh)을 발급하는 유스케이스 — 프로덕션 배포 전 제거."""

from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, AuthErrorCode
from app.core.application.auth.helpers.session_builder import session_issued
from app.core.domain.services.auth.session_token_service import SessionTokenService
from app.core.ports.queries.auth_queries import AuthQueries
from app.core.ports.repositories.auth_repository import AuthRepository


class DevAuthTokenUsecase:
    def __init__(
        self,
        auth_repository: AuthRepository,
        auth_queries: AuthQueries,
        session_tokens: SessionTokenService,
        *,
        enabled: bool = False,
        # 시각만 주입한다 — TTL·id 팩토리는 발급 서비스의 정책이라 그쪽 생성자가 진다.
        clock=utc_now,
    ):
        """개발 토큰 발급에 필요한 포트와 enabled 게이트·시계를 주입받아 보관한다."""
        self.auth_repository = auth_repository
        self.auth_queries = auth_queries
        self.session_tokens = session_tokens
        self.enabled = enabled
        self.clock = clock

    # req 는 원시값으로 받는다(HTTP DTO 를 모른다) — 라우터가 request.member_id/store_id 를
    # 풀어서 넘긴다. 덕분에 이 usecase 는 HTTP 외 채널(테스트/CLI)에서도 그대로 호출 가능.
    def execute(self, *, member_id: UUID | None = None, store_id: UUID | None = None):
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
            context = self.auth_queries.find_active_membership_context_by_member_id_and_store_id(
                member_id,
                store_id,
            )
        # 개발용 발급은 seed 된 멤버십을 전제하므로 소속 없는 갈래가 없다 —
        # `issue_session` 은 컨텍스트가 없거나 쓸 수 없으면 예외를 던진다.
        #
        tokens = self.session_tokens.issue_session(context, now=self.clock())
        return session_issued(context, tokens)
