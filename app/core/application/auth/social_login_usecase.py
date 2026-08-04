"""소셜 자격증명을 검증해 회원을 확정하고, 활성 멤버십 유무에 따라 매장 가입 토큰 또는 세션 토큰쌍을 발급하는 유스케이스."""

import logging


from app.common.clock import utc_now
from app.common.error.app_exception import AppException
from app.common.error.errorcode.auth_error_code import AuthErrorCode
from app.core.application.auth.helpers.session_builder import session_issued
from app.core.domain.services.auth_service import (
    ACCESS_TOKEN_TTL,
    JOIN_STORE_TOKEN_TTL,
    REFRESH_TOKEN_TTL,
    issue_join_store_token,
    issue_session_tokens,
)
from app.core.ports.contracts.session import SessionIssued, StoreJoinRequired
from app.core.domain.models.member.member import Member
from app.core.ports.queries.auth_queries import AuthQueries
from app.core.ports.repositories.auth_repository import AuthRepository
from app.core.ports.repositories.member_repository import MemberRepository
from app.core.ports.unit_of_work import UnitOfWork
from app.core.ports.external.auth_token import TokenIssuer
from app.core.ports.external.social_auth import (
    OAuthCredentialType,
    SocialCredential,
    SocialProviderVerifier,
)
from app.core.ports.repositories.auth_repository import OAuthProvider

logger = logging.getLogger(__name__)


class SocialLoginUsecase:
    def __init__(
        self,
        member_repository: MemberRepository,
        auth_repository: AuthRepository,
        auth_queries: AuthQueries,
        social_verifier: SocialProviderVerifier,
        token_issuer: TokenIssuer,
        unit_of_work: UnitOfWork,
        *,
        # clock/token_id_factory/ttl을 주입 가능하게 열어둠 — 부작용(현재시각·랜덤 ID)을
        # 인자로 밀어내 테스트에서 시간·토큰 발급을 고정할 수 있게 하기 위함.
        clock=utc_now,
        token_id_factory=None,
        access_token_ttl=ACCESS_TOKEN_TTL,
        refresh_token_ttl=REFRESH_TOKEN_TTL,
        join_store_token_ttl=JOIN_STORE_TOKEN_TTL,
    ):
        """소셜 로그인에 필요한 포트(회원저장소·인증저장소·인증조회·소셜 검증기·토큰 발급기·트랜잭션 경계)와 시간·TTL 정책값을 주입받아 보관한다."""
        self.member_repository = member_repository
        self.auth_repository = auth_repository
        self.auth_queries = auth_queries
        self.social_verifier = social_verifier
        self.token_issuer = token_issuer
        self.unit_of_work = unit_of_work
        self.clock = clock
        self.token_id_factory = token_id_factory
        self.access_token_ttl = access_token_ttl
        self.refresh_token_ttl = refresh_token_ttl
        self.join_store_token_ttl = join_store_token_ttl

    # req 는 원시값으로 받는다(HTTP DTO 를 모른다) — 라우터가 request 필드를 풀어 넘긴다.
    # raw_nonce/provider_client_id 는 provider별 선택값이라 기본 None(없어도 안전 통과).
    def execute(
        self,
        *,
        provider: OAuthProvider,
        credential_type: OAuthCredentialType,
        credential: str,
        raw_nonce: str | None = None,
        provider_client_id: str | None = None,
    ) -> SessionIssued | StoreJoinRequired:
        """소셜 자격증명을 검증해 회원을 확정하고, 매장 소속 유무에 따라 세션 또는 가입 토큰을 돌려준다.

        반환은 `SessionIssued` 또는 `StoreJoinRequired` 다 — 둘은 담는 값이 달라서 한 형태로
        합치지 않는다(전에는 같은 dict 8키를 공유하느라 `membership_status="none"` 이라는 없는
        상태값을 지어내야 했다). HTTP 응답 모양으로 옮기는 것은 라우터 몫이다.
        """
        account = self.social_verifier.verify(
            SocialCredential(
                provider=provider,
                credential_type=credential_type,
                credential=credential,
                raw_nonce=raw_nonce,
                provider_client_id=provider_client_id,
            )
        )

        member = self.member_repository.claim(
            Member.register(
                oauth_provider=account.provider,
                oauth_subject=account.oauth_subject,
                name=account.display_name,
                email=account.email,
                now=self.clock(),
            )
        )

        if not member.is_usable():
            raise AppException(AuthErrorCode.AUTH_MEMBER_NOT_ALLOWED)

        logger.info(
            "소셜 계정 인증 완료",
            extra={
                "_obs": {
                    "event": "auth_member_resolved",
                    "log_group": "audit",
                    "payload": {
                        "provider": account.provider,
                        "member_id": str(member.id),
                    },
                }
            },
        )

        # 로그인은 어느 매장으로 들어올지 지정하지 않으므로 store_id 없이 조회한다 —
        # 활성 멤버십이 여럿이면 저장소가 **가장 먼저 소속된 매장**을 고른다(1108990).
        # 소속이 없으면 None 이고, 그 갈래를 어떻게 다룰지는 도메인이 정한다.
        context = self.auth_queries.find_active_membership_context_by_member_id(member.id)

        # **갈래는 여기가 진다** — "소속이 있나"로 로그인 시나리오가 갈리기 때문이다.
        # 2026-08-04 전에는 도메인의 `grant_tokens` 가 이 갈래를 들고 있었는데, 그 함수를
        # 쓰는 호출부가 여기 하나뿐이라 갈래를 올리고 걷었다(껍데기 둘이 함께 사라졌다).
        if context is None:
            return StoreJoinRequired(
                member_id=member.id,
                join_store_token=issue_join_store_token(
                    self.token_issuer,
                    member.id,
                    now=self.clock(),
                    join_store_token_ttl=self.join_store_token_ttl,
                ),
            )

        # 경계는 여기서 연다 — 선행 활성 토큰 폐기와 새 행 INSERT 가 한 덩어리여야
        # "회원당 활성 토큰 1개"(부분 유니크)가 지켜진다.
        with self.unit_of_work:
            tokens = issue_session_tokens(
                self.auth_repository,
                self.token_issuer,
                context,
                now=self.clock(),
                token_id_factory=self.token_id_factory,
                access_token_ttl=self.access_token_ttl,
                refresh_token_ttl=self.refresh_token_ttl,
            )
        result = session_issued(context, tokens)

        logger.info(
            "로그인 성공",
            extra={
                "_obs": {
                    "event": "auth_login_success",
                    "log_group": "audit",
                    "payload": {
                        "member_id": str(result.member_id),
                        "store_id": str(result.store_id),
                        "store_role": result.store_role,
                        "provider": account.provider,
                    },
                }
            },
        )
        return result
