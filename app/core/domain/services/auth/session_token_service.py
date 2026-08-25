"""domain · Service — 세션·가입 토큰을 **발급한다**.

목적: 허용된 컨텍스트에 세션 토큰쌍을 내주고, 소속이 아직 없는 회원에게는 가입 토큰을 준다.
핵심 책임: 클레임을 세우고 refresh 행을 갈아 끼운 뒤 서명한다.
경계: **트랜잭션을 열지 않는다**(Service 부품 §8). 폐기+삽입을 한 덩어리로 묶는 일은 저장
      불변식이라 저장소가 진다(`RefreshTokenRepository.replace_active`).
주요 협력자: RefreshTokenRepository(정본) · TokenIssuer(서명). 둘 다 포트라 JWT 도 DB 도
      모른다. 게이트는 `SessionGateService`(동레이어 서비스)가 진다.

**클래스인 이유**는 포트를 주입받기 때문이다(Service 부품 §1: *"포트를 주입받아야 하면
클래스로 둔다. 주입 대상은 생성자에서 받는다"*). 저장소·발급기·TTL 셋·id 팩토리는 이
서비스의 정책이라 생성자가 지고, 호출부는 그 배관을 들고 다니지 않는다.

판정(게이트)은 짝인 `SessionGateService` 가 진다 — 성질이 달라 파일을 가른다.

**왜 발급까지 도메인인가.** "소속이 없으면 세션 대신 가입 토큰"은 사업 규칙이다. 다만 사업
규칙이냐가 층을 가르지는 않는다 — 응용도 절차를 담는다. 여기 두는 진짜 이유는 **찾는 자리를
하나로 만들기 위해서다**(은수 결정).
"""

from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from app.core.domain.models.auth.refresh_token import RefreshToken
from app.core.domain.services.auth.session_gate_service import SessionGateService
from app.core.ports.contracts.session import SessionContextView, SessionTokens
from app.core.ports.external.auth_token import (
    AccessTokenClaims,
    JoinStoreTokenClaims,
    RefreshTokenClaims,
    TokenIssuer,
)
from app.core.ports.repositories.refresh_token_repository import RefreshTokenRepository

# access 는 짧게(탈취 노출 최소) · refresh 는 길게(재로그인 빈도) · 가입 토큰은 아주 짧게.
ACCESS_TOKEN_TTL = timedelta(minutes=15)
REFRESH_TOKEN_TTL = timedelta(days=60)
JOIN_STORE_TOKEN_TTL = timedelta(minutes=10)


class SessionTokenService:
    def __init__(
        self,
        repository: RefreshTokenRepository,
        token_issuer: TokenIssuer,
        session_gate_service: SessionGateService,
        *,
        access_token_ttl: timedelta = ACCESS_TOKEN_TTL,
        refresh_token_ttl: timedelta = REFRESH_TOKEN_TTL,
        join_store_token_ttl: timedelta = JOIN_STORE_TOKEN_TTL,
        token_id_factory: Callable[[], UUID] = uuid4,
    ):
        """포트와 **정책값**을 여기서 받는다.

        TTL·id 팩토리가 생성자에 있는 이유는 그것이 이 서비스의 정책이지 호출마다 달라지는
        값이 아니어서다. 호출부는 넘기지 않는다.

        `token_id_factory` 를 주입 가능하게 두는 것은 테스트가 토큰 id 를 고정하기 위해서다
        (시각은 호출부의 `now` 가 진다 — clock 규약 §3).
        """
        self.repository = repository
        self.token_issuer = token_issuer
        # 발급 앞단의 판정. 포트를 안 든다 — 컨텍스트는 호출부가 이미 조회해 넘긴다.
        # 그 서비스가 포트를 들면 발급 경로가 같은 컨텍스트를 한 번 더 읽는다.
        self.session_gate_service = session_gate_service
        self.access_token_ttl = access_token_ttl
        self.refresh_token_ttl = refresh_token_ttl
        self.join_store_token_ttl = join_store_token_ttl
        self.token_id_factory = token_id_factory

    def issue_session(self, context: SessionContextView | None, *, now: datetime) -> SessionTokens:
        """세션 토큰쌍을 발급하고 refresh 행을 남긴다. 소속이 없거나 잘못됐으면 거부한다.

        1. 게이트를 태운다 — 여기서 걸리면 아무것도 안 쓴다.
        2. 클레임과 refresh 엔티티를 세운다.
        3. 활성 토큰을 갈아 끼운다(폐기+삽입은 저장소가 한 덩어리로 진다).
        4. **서명은 그 뒤다** — DB 를 쥔 채 서명하면 창만 길어진다.

        Raises:
            AppException: 게이트가 거절하면. "아직 소속이 없다"와 "소속이 잘못됐다"를 가르는
                것은 호출부다 — 전자는 `issue_join_store` 로 간다.
        """
        allowed = self.session_gate_service.ensure_session_context_allowed(context)
        access_claims = AccessTokenClaims(
            member_id=allowed.member.id,
            store_id=allowed.store.id,
            store_role=allowed.membership.store_role,
            expires_at=now + self.access_token_ttl,
        )
        token = RefreshToken.issue(
            id=self.token_id_factory(),
            member_id=allowed.member.id,
            now=now,
            ttl=self.refresh_token_ttl,
        )
        refresh_claims = RefreshTokenClaims(
            token_id=token.id,
            member_id=token.member_id,
            expires_at=token.expires_at,
        )
        self.repository.replace_active(allowed.member.id, token, now=now)
        return SessionTokens(
            access_token=self.token_issuer.issue_access_token(access_claims),
            refresh_token=self.token_issuer.issue_refresh_token(refresh_claims),
        )

    def rotate_session(
        self,
        context: SessionContextView | None,
        *,
        old_token_id: UUID,
        now: datetime,
    ) -> SessionTokens:
        """제출된 refresh 를 새 토큰쌍으로 회전한다. 옛 행은 그 자리에서 폐기된다.

        `issue_session` 과 순서가 같고 **저장 슬롯만 다르다** — 저쪽은 회원 기준으로 갈아
        끼우고(`replace_active`), 여기는 제출된 토큰을 지목해 회전한다(`rotate_active`).
        지목이 필요한 이유는 회전에서 "이미 폐기됨"이 탈취 정황이라 거절돼야 하기 때문이다.

        1. 게이트를 태운다 — 토큰이 멀쩡해도 소속이 죽었으면 세션을 못 잇는다.
        2. 클레임과 새 refresh 엔티티를 세운다.
        3. 옛 행 폐기 + 새 행 삽입을 저장소가 한 덩어리로 진다.
        4. **서명은 그 뒤다** — DB 를 쥔 채 서명하면 창만 길어진다.

        Args:
            context: 회전 대상 회원의 소속 컨텍스트. 없으면 게이트가 거절한다.
            old_token_id: 폐기할 토큰. 호출자가 검증한 클레임의 식별자다.
            now: 폐기·발급 기준 시각.
        Returns:
            새 access/refresh 쌍.
        Raises:
            AppException: 게이트가 거절하거나, 지목한 토큰이 이미 폐기됐으면
                `AUTH_REFRESH_TOKEN_REVOKED`.
        """
        allowed = self.session_gate_service.ensure_session_context_allowed(context)

        access_claims = AccessTokenClaims(
            member_id=allowed.member.id,
            store_id=allowed.store.id,
            store_role=allowed.membership.store_role,
            expires_at=now + self.access_token_ttl,
        )
        token = RefreshToken.issue(
            id=self.token_id_factory(),
            member_id=allowed.member.id,
            now=now,
            ttl=self.refresh_token_ttl,
        )
        refresh_claims = RefreshTokenClaims(
            token_id=token.id,
            member_id=token.member_id,
            expires_at=token.expires_at,
        )

        self.repository.rotate_active(old_token_id, token, now=now)

        return SessionTokens(
            access_token=self.token_issuer.issue_access_token(access_claims),
            refresh_token=self.token_issuer.issue_refresh_token(refresh_claims),
        )

    def issue_join_store(self, member_id: UUID, *, now: datetime) -> str:
        """매장 가입 토큰 한 장. **저장하지 않는다** — 서명만 하고 끝이다.

        세션은 (회원, 매장, 역할) 삼중항이라 소속 없이는 성립하지 않는다(`AccessTokenClaims`
        가 `store_id`·`store_role` 을 필수로 요구한다). 소속이 **아직 없는** 회원에게 주는
        것이 이 토큰이고, 소속이 **잘못된**(정지·보관·비활성 매장) 회원은 거부다.

        둘 중 무엇을 줄지 고르는 것은 로그인 시나리오의 모양이라 호출부가 진다.
        """
        return self.token_issuer.issue_join_store_token(
            JoinStoreTokenClaims(member_id=member_id, expires_at=now + self.join_store_token_ttl)
        )
