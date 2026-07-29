"""DEVELOPMENT TEST ONLY. 개발/테스트 환경에서 임의 멤버십에 세션 토큰쌍(access/refresh)을 발급하는 유스케이스 — 프로덕션 배포 전 제거."""

from app.common.clock import utc_now
from app.common.error import AppException, AuthErrorCode
from app.core.domain.services.auth_service import ACCESS_TOKEN_TTL, REFRESH_TOKEN_TTL, issue_tokens
from app.core.ports.contracts.session import StoreJoinRequired
from app.core.ports.repositories.auth_repository import AuthRepository
from app.core.ports.external.auth_token import TokenIssuer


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
        result = issue_tokens(
            self.auth_repository,
            self.token_issuer,
            member_id,
            now=self.clock(),
            context=context,
            token_id_factory=self.token_id_factory,
            access_token_ttl=self.access_token_ttl,
            refresh_token_ttl=self.refresh_token_ttl,
        )
        if isinstance(result, StoreJoinRequired):
            # 개발용 발급은 seed 된 멤버십을 전제로 한다 — 없으면 발급이 아니라 오류다.
            raise AppException(AuthErrorCode.AUTH_MEMBERSHIP_NOT_FOUND)
        return result
