#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/auth]
# 왜 이 레이어인가: 소셜 로그인이라는 하나의 유스케이스를 '조율'한다 —
#   소셜 검증기로 계정 확인 → 저장소로 멤버/멤버십 조회·생성 → 토큰 발급기로
#   가입/세션 토큰 발급 → 응답 dict 조립. 자기만의 비즈니스 규칙(판정)은
#   application/auth의 헬퍼(ensure_*, issue_*)에 위임하고, I/O는 전부 포트로만 나간다.
# 의존 규칙: application → (ports, domain)만. 어댑터/FastAPI/DB 직접 import 금지.
# 경계 점검: ✅ import는 ports.auth_repository/auth_token/social_auth(순수 계약)와
#   같은 application 계층 헬퍼(current_session)뿐. 구체 어댑터·프레임워크 참조 0,
#   모든 외부 접촉(verify/find_or_create/issue_*)이 주입된 포트 인터페이스 경유.
#═══════════════════════════════════════════════════════
"""소셜 로그인 유스케이스.

목적: 외부 소셜 자격증명(Apple/Google 등)을 검증해 회원을 식별/생성하고,
멤버십 상태에 따라 '매장 가입 토큰' 또는 '세션 토큰 쌍(access/refresh)'을 발급한다.

핵심 책임:
- 소셜 계정 검증 → 회원 확정 → 로그인 허용 판정 → 토큰 발급의 흐름 조율
- 활성 멤버십 유무로 두 갈래 응답(가입 유도 vs 정상 로그인)을 분기

주요 협력자(모두 포트/application 헬퍼 경유):
- SocialProviderVerifier: 소셜 자격증명 검증(SocialCredential → account)
- AuthRepository: 회원/멤버십 컨텍스트 조회·생성
- TokenIssuer: 가입 토큰 및 세션 토큰 발급
- current_session 헬퍼: 정책 판정(ensure_*)·토큰 쌍 발급(issue_session_token_pair)
"""

import logging

from app.common.clock import utc_now
from app.core.application.auth.helpers.token_issuing import (
    ACCESS_TOKEN_TTL,
    JOIN_STORE_TOKEN_TTL,
    REFRESH_TOKEN_TTL,
    issue_session_token_pair,
)
from app.core.domain.services.auth_policy import (
    can_claim_pending,
    ensure_member_allowed,
    ensure_session_context_allowed,
    normalize_email,
    resolve_member_name,
)
from app.core.ports.auth_repository import AuthRepository
from app.core.ports.auth_token import JoinStoreTokenClaims, TokenIssuer
from app.core.ports.social_auth import SocialCredential, SocialProviderVerifier

logger = logging.getLogger(__name__)


class SocialLoginUsecase:
    def __init__(
        self,
        auth_repository: AuthRepository,
        social_verifier: SocialProviderVerifier,
        token_issuer: TokenIssuer,
        *,
        # clock/token_id_factory/ttl을 주입 가능하게 열어둠 — 부작용(현재시각·랜덤 ID)을
        # 인자로 밀어내 테스트에서 시간·토큰 발급을 고정할 수 있게 하기 위함.
        clock=utc_now,
        token_id_factory=None,
        access_token_ttl=ACCESS_TOKEN_TTL,
        refresh_token_ttl=REFRESH_TOKEN_TTL,
        join_store_token_ttl=JOIN_STORE_TOKEN_TTL,
    ):
        """소셜 로그인에 필요한 포트(저장소·소셜 검증기·토큰 발급기)와 시간·TTL 정책값을 주입받아 보관한다."""
        self.auth_repository = auth_repository
        self.social_verifier = social_verifier
        self.token_issuer = token_issuer
        self.clock = clock
        self.token_id_factory = token_id_factory
        self.access_token_ttl = access_token_ttl
        self.refresh_token_ttl = refresh_token_ttl
        self.join_store_token_ttl = join_store_token_ttl

    # req 는 원시값으로 받는다(HTTP DTO 를 모른다) — 라우터가 request 필드를 풀어 넘긴다.
    # raw_nonce/provider_client_id 는 provider별 선택값이라 기본 None(없어도 안전 통과).
    def execute(self, provider, credential_type, credential, raw_nonce=None, provider_client_id=None):
        """소셜 자격증명을 검증해 회원을 확정하고, 활성 멤버십 유무에 따라 가입 토큰 또는 세션 토큰쌍을 발급해 응답 dict로 돌려준다."""
        account = self.social_verifier.verify(
            SocialCredential(
                provider=provider,
                credential_type=credential_type,
                credential=credential,
                raw_nonce=raw_nonce,
                provider_client_id=provider_client_id,
            )
        )
        # 회원 확정의 도메인 규칙(정규화·claim 판정·기본 이름)은 여기(application)에서 적용하고,
        # 저장소에는 그 결과값만 넘긴다 — 저장소가 도메인 policy 를 몰라도 되게 한다.
        email_normalized = normalize_email(account.email)
        member = self.auth_repository.find_or_create_member_by_oauth(
            oauth_provider=account.provider,
            oauth_subject=account.oauth_subject,
            email_normalized=email_normalized,
            name=account.display_name,
            resolved_name=resolve_member_name(account.display_name),
            can_claim=can_claim_pending(
                email_verified=account.email_verified, email_normalized=email_normalized
            ),
        )
        ensure_member_allowed(member)

        logger.info(
            "소셜 계정 인증 완료",
            extra={"_obs": {
                "event": "auth_member_resolved",
                "log_group": "audit",
                "payload": {
                    "provider": account.provider,
                    "member_id": str(member.id),
                },
            }},
        )

        # 분기점: 활성 멤버십(매장 소속)이 없으면 세션을 열지 않고 '매장 가입 토큰'만 발급해
        # 가입 플로우로 유도한다. access/refresh는 None으로 남긴다(아직 로그인 아님).
        context = self.auth_repository.find_active_membership_context_by_member_id(member.id)
        if context is None:
            join_store_token = self.token_issuer.issue_join_store_token(
                JoinStoreTokenClaims(
                    member_id=member.id,
                    expires_at=self.clock() + self.join_store_token_ttl,
                )
            )
            return {
                "member_id": str(member.id),
                "store_id": None,
                "store_role": None,
                "membership_status": "none",
                "requires_store_invite": True,
                "join_store_token": join_store_token,
                "access_token": None,
                "refresh_token": None,
            }

        # 정상 로그인 경로: 멤버십 컨텍스트 정책 검증 후 세션 토큰 쌍 발급.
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
        logger.info(
            "로그인 성공",
            extra={"_obs": {
                "event": "auth_login_success",
                "log_group": "audit",
                "payload": {
                    "member_id": str(context.member.id),
                    "store_id": str(context.store.id),
                    "store_role": context.membership.store_role,
                    "provider": account.provider,
                },
            }},
        )
        return {
            "member_id": str(context.member.id),
            "store_id": str(context.store.id),
            "store_role": context.membership.store_role,
            "membership_status": context.membership.status,
            "requires_store_invite": False,
            "join_store_token": None,
            "access_token": access_token,
            "refresh_token": refresh_token,
        }
