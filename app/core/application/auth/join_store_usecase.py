"""초대코드 매장 합류 유스케이스.

목적: 조인 스토어 토큰과 초대코드를 받아 회원을 매장 멤버십에 합류시키고,
      로그인 상태를 여는 세션 토큰 쌍을 발급한다.
핵심 책임: 토큰 검증 → 멤버십 생성 → 세션 허용 확인 → 토큰 발급 → 감사 로깅의 조율.
주요 협력자:
  - 포트 MemberRepository: 초대코드로 멤버십 생성(use_invitation_to_create_membership).
  - 포트 AuthRepository: 리프레시 토큰 저장(발급 헬퍼 내부).
  - 포트 TokenIssuer/TokenVerifier: 조인 토큰 검증 및 세션 토큰 서명.
  - application/auth/helpers/token_issuing.issue_session_token_pair: 세션 토큰쌍 발급·리프레시 저장 위임.
  - domain/services/auth_service.ensure_session_context_allowed: 세션 허용 정책 판정.
"""

import logging

from app.common.clock import utc_now
from app.common.error import AppException, AuthErrorCode
from app.core.domain.services.auth_service import ACCESS_TOKEN_TTL, REFRESH_TOKEN_TTL, issue_tokens
from app.core.ports.contracts.session import StoreJoinRequired
from app.core.ports.repositories.auth_repository import AuthRepository
from app.core.ports.repositories.member_repository import MemberRepository
from app.core.ports.external.auth_token import TokenIssuer, TokenVerifier

logger = logging.getLogger(__name__)


# TODO : 멤버쉽 도메인으로 이관
class JoinStoreUsecase:
    def __init__(
        self,
        member_repository: MemberRepository,
        auth_repository: AuthRepository,
        token_service: TokenIssuer | TokenVerifier,
        *,
        # clock/token_id_factory/ttl은 부작용원(시간·랜덤·정책)을 인자로 주입 —
        # 유스케이스를 결정론적으로 테스트 가능하게 하려는 의도.
        clock=utc_now,
        token_id_factory=None,
        access_token_ttl=ACCESS_TOKEN_TTL,
        refresh_token_ttl=REFRESH_TOKEN_TTL,
    ):
        # 초대코드 소진·멤버십 생성은 member 저장소, 리프레시 토큰 저장은 auth 저장소가 담당.
        self.member_repository = member_repository
        self.auth_repository = auth_repository
        self.token_service = token_service
        self.clock = clock
        self.token_id_factory = token_id_factory
        self.access_token_ttl = access_token_ttl
        self.refresh_token_ttl = refresh_token_ttl

    # req 는 원시값으로 받는다(HTTP DTO 를 모른다) — 라우터가 join_store_token/invite_code 를 풀어 넘긴다.
    def execute(self, join_store_token, invite_code):
        # 1) 조인 토큰을 신뢰 가능한 member_id로 환원(위조/만료 검증은 토큰 서비스 책임).
        claims = self.token_service.verify_join_store_token(join_store_token)
        # 2) 초대코드 소진과 멤버십 생성은 한 번의 포트 호출로 위임 — 원자성은 어댑터 몫.
        context = self.member_repository.use_invitation_to_create_membership(
            claims.member_id,
            invite_code,
        )
        # 3) 검증·발급은 단일 진입점에 맡긴다. 방금 만든 컨텍스트를 그대로 넘겨 재조회를 아끼고,
        #    무엇보다 **어느 매장인지 확정된 상태**를 유지한다 — 활성 멤버십이 여럿일 수 있어
        #    member_id 만으로 다시 고르면 방금 가입한 매장이 아닐 수 있다(20260728_0001).
        result = issue_tokens(
            self.auth_repository,
            self.token_service,
            context.member.id,
            now=self.clock(),
            context=context,
            token_id_factory=self.token_id_factory,
            access_token_ttl=self.access_token_ttl,
            refresh_token_ttl=self.refresh_token_ttl,
        )
        if isinstance(result, StoreJoinRequired):
            # 여기 올 수 없다 — 바로 위에서 멤버십을 확보했다. 오면 그건 버그다.
            raise AppException(AuthErrorCode.AUTH_MEMBERSHIP_NOT_FOUND)

        logger.info(
            "초대코드로 매장 합류",
            extra={
                "_obs": {
                    "event": "auth_store_joined",
                    "log_group": "audit",  # 합류는 보안 감사 대상 이벤트로 분류.
                    "payload": {
                        "member_id": str(result.member_id),
                        "store_id": str(result.store_id),
                        "store_role": result.store_role,
                    },
                }
            },
        )
        return result
