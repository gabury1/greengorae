# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/member]
# 왜 이 레이어인가: "초대코드로 매장 합류" 단일 유스케이스를 조율한다 — 조인 토큰 검증 →
#   초대코드로 멤버십 생성 → 세션 허용 판정 → 액세스/리프레시 토큰 쌍 발급 → 감사 로그.
#   자체 비즈니스 규칙(판정식·정책 상수)을 소유하지 않고, 포트(AuthRepository·TokenIssuer/Verifier)와
#   공유 auth 헬퍼(current_session)만 순서대로 엮어 하나의 시나리오를 완성하는 조정자다.
#   직접 I/O(DB/토큰서명)는 전부 포트/서비스 뒤로 밀어냈다.
# 의존 규칙: application → ports·domain 만. adapters·fastapi·sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import는 app.core.ports.* (계약)와 app.core.application.auth.current_session
#   (동일 application 레이어의 공유 유스케이스 로직)뿐 — 어댑터/인프라/웹프레임워크 직접 참조 0.
#   repository·token_service는 생성자로 주입되는 포트 타입이라 구체 구현을 모른다(의존성 역전 준수).
# ═══════════════════════════════════════════════════════
"""초대코드 매장 합류 유스케이스.

목적: 조인 스토어 토큰과 초대코드를 받아 회원을 매장 멤버십에 합류시키고,
      로그인 상태를 여는 세션 토큰 쌍을 발급한다.
핵심 책임: 토큰 검증 → 멤버십 생성 → 세션 허용 확인 → 토큰 발급 → 감사 로깅의 조율.
주요 협력자:
  - 포트 AuthRepository: 초대코드로 멤버십 생성, 리프레시 토큰 저장(발급 헬퍼 내부).
  - 포트 TokenIssuer/TokenVerifier: 조인 토큰 검증 및 세션 토큰 서명.
  - application/auth/current_session: 세션 허용 판정·토큰쌍 발급·의존성 가드 등 공유 로직.
"""

import logging

from app.common.clock import utc_now
from app.core.application.auth.helpers.token_issuing import (
    ACCESS_TOKEN_TTL,
    REFRESH_TOKEN_TTL,
    issue_session_token_pair,
)
from app.core.domain.services.auth_policy import (
    ensure_session_context_allowed,
)
from app.core.ports.auth_repository import AuthRepository
from app.core.ports.member_repository import MemberRepository
from app.core.ports.auth_token import TokenIssuer, TokenVerifier

logger = logging.getLogger(__name__)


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
        # 3) 생성된 세션 컨텍스트가 로그인 허용 상태인지 정책 판정.
        context = ensure_session_context_allowed(context)
        # 4) 액세스+리프레시 토큰 발급(리프레시 저장까지 헬퍼가 포트로 처리).
        access_token, refresh_token = issue_session_token_pair(
            self.auth_repository,
            self.token_service,
            context,
            self.clock(),
            self.token_id_factory,
            self.access_token_ttl,
            self.refresh_token_ttl,
        )
        logger.info(
            "초대코드로 매장 합류",
            extra={
                "_obs": {
                    "event": "auth_store_joined",
                    "log_group": "audit",  # 합류는 보안 감사 대상 이벤트로 분류.
                    "payload": {
                        "member_id": str(context.member.id),
                        "store_id": str(context.store.id),
                        "store_role": context.membership.store_role,
                    },
                }
            },
        )
        return {
            "member_id": str(context.member.id),
            "store_id": str(context.store.id),
            "store_role": context.membership.store_role,
            "membership_status": context.membership.status,
            "access_token": access_token,
            "refresh_token": refresh_token,
        }
