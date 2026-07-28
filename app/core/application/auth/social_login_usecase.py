"""소셜 자격증명을 검증해 회원을 확정하고, 활성 멤버십 유무에 따라 매장 가입 토큰 또는 세션 토큰쌍을 발급하는 유스케이스."""

import logging

from uuid6 import uuid7

from app.common.clock import utc_now
from app.core.application.auth.helpers.token_issuing import (
    ACCESS_TOKEN_TTL,
    JOIN_STORE_TOKEN_TTL,
    REFRESH_TOKEN_TTL,
    issue_session_token_pair,
)
from app.core.domain.models.member.member import Member
from app.core.domain.services.auth_service import (
    ensure_member_allowed,
    ensure_session_context_allowed,
)
from app.core.ports.repositories.auth_repository import AuthRepository
from app.core.ports.repositories.member_repository import MemberRepository
from app.core.ports.external.auth_token import JoinStoreTokenClaims, TokenIssuer
from app.core.ports.external.social_auth import SocialCredential, SocialProviderVerifier

logger = logging.getLogger(__name__)


class SocialLoginUsecase:
    def __init__(
        self,
        member_repository: MemberRepository,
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
        """소셜 로그인에 필요한 포트(회원저장소·인증저장소·소셜 검증기·토큰 발급기)와 시간·TTL 정책값을 주입받아 보관한다."""
        self.member_repository = member_repository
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
    def execute(
        self,
        provider,
        credential_type,
        credential,
        raw_nonce=None,
        provider_client_id=None,
    ):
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
        # 회원을 어떻게 세울지는 엔티티가 안다 — 이름이 없으면 기본 이름, 이메일은 값객체가
        # 정규화. 저장소에는 판정이 끝난 엔티티를 넘기고, 저장소는 찾고 저장하는 일만 한다.
        # 이미 아는 신원이면 여기서 만든 엔티티는 버려지고 저장된 회원이 돌아온다.
        member = self.member_repository.find_or_create_member_by_oauth(
            Member.register(
                id=uuid7(),
                oauth_provider=account.provider,
                oauth_subject=account.oauth_subject,
                name=account.display_name,
                email=account.email,
                now=self.clock(),
            )
        )
        ensure_member_allowed(member)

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
            extra={
                "_obs": {
                    "event": "auth_login_success",
                    "log_group": "audit",
                    "payload": {
                        "member_id": str(context.member.id),
                        "store_id": str(context.store.id),
                        "store_role": context.membership.store_role,
                        "provider": account.provider,
                    },
                }
            },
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
