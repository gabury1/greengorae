"""application · Usecase — 제출된 refresh 토큰을 회전해 새 세션 토큰쌍을 낸다.

옛 토큰을 폐기하고 새 토큰을 넣는 일이 **한 트랜잭션**이라, 이 파일이 지는 것은 그 경계와
"어느 실패에 무엇을 던지나"의 순서다. 판정 자체는 전부 엔티티·게이트가 쥔다.

- 검증 → 대조 → 폐기·만료 갈래 → 소속 게이트 → 회전(한 트랜잭션) → 서명.
- 판정은 짓지 않는다. 위조 대조는 `RefreshToken.matches`, 폐기·만료는 그 엔티티의 술어,
  세션 허용은 `ensure_session_context_allowed` 가 진다.
- 트랜잭션은 **여기서 연다**(`UnitOfWork`). 폐기와 삽입이 갈리면 세션이 유실되거나
  활성 토큰이 둘이 되려다 `uq_refresh_tokens_active_member` 에서 터진다.
- NOTE **폐기와 만료를 `is_usable(now)` 하나로 접지 마라.** 폐기는 탈취 정황이라 security
  로그를 남기고 `AUTH_REFRESH_TOKEN_REVOKED` 를, 만료는 그냥 `AUTH_TOKEN_EXPIRED` 를 준다.
  접으면 재사용 탐지 로그가 사라진다.
- NOTE **회전이 원자 `AuthRepository.rotate` 였던 자리다**(2026-08-02 전환). 그 슬롯은
  `WHERE id = :old AND revoked_at IS NULL` 의 rowcount 로 재사용을 판정해
  `RefreshToken.revoke` 의 멱등 가드를 복제하고 있었다. 지금은 판정이 엔티티
  (`revoke_for_rotation`)로, 원자성이 `UnitOfWork` 로 갈렸다.
"""

import logging
from datetime import datetime, timedelta
from typing import Callable
from uuid import UUID, uuid4

from pydantic import BaseModel

from app.common.clock import utc_now
from app.common.error import AppException, AuthErrorCode
from app.core.application.auth.helpers.token_audit import token_id_hash
from app.core.domain.services.auth.session_gate_service import ensure_session_context_allowed
from app.core.domain.services.auth.session_token_service import (
    ACCESS_TOKEN_TTL,
    REFRESH_TOKEN_TTL,
)
from app.core.domain.models.auth.refresh_token import RefreshToken
from app.core.ports.queries.auth_queries import AuthQueries
from app.core.ports.repositories.auth_repository import AuthRepository
from app.core.ports.unit_of_work import UnitOfWork
from app.core.ports.external.auth_token import (
    AccessTokenClaims,
    RefreshTokenClaims,
    TokenIssuer,
    TokenVerifier,
)

logger = logging.getLogger(__name__)


class RefreshTokenResult(BaseModel):
    """회전으로 새로 나온 토큰쌍. 옛 refresh 는 이 응답이 나가는 시점에 이미 폐기됐다."""

    access_token: str  # 15분. 매장·역할이 클레임에 박혀 있다
    refresh_token: str  # 60일. 다음 회전까지 클라이언트가 보관하는 값


class RefreshTokenUsecase:
    def __init__(
        self,
        auth_repository: AuthRepository,
        auth_queries: AuthQueries,
        token_service: TokenIssuer | TokenVerifier,
        unit_of_work: UnitOfWork,
        *,
        clock: Callable[[], datetime] = utc_now,
        token_id_factory: Callable[[], UUID] = uuid4,
        access_token_ttl: timedelta = ACCESS_TOKEN_TTL,
        refresh_token_ttl: timedelta = REFRESH_TOKEN_TTL,
    ):
        self.auth_repository = auth_repository
        self.auth_queries = auth_queries
        self.token_service = token_service
        self.unit_of_work = unit_of_work
        self.clock = clock
        self.token_id_factory = token_id_factory
        self.access_token_ttl = access_token_ttl
        self.refresh_token_ttl = refresh_token_ttl

    def execute(self, *, refresh_token: str) -> RefreshTokenResult:
        """제출된 refresh 토큰을 회전해 새 토큰쌍을 낸다. 옛 토큰은 그 자리에서 폐기된다.

        1. 토큰을 검증해 클레임으로 환원하고, 그 id 로 저장된 행을 읽는다.
        2. 행이 없거나 id·소유주가 클레임과 어긋나면 위조로 보고 거절한다.
        3. 폐기·만료를 **갈라서** 본다 — 폐기는 탈취 정황이라 security 로그가 붙는다.
        4. 소속 게이트를 태운다. 토큰이 멀쩡해도 소속이 죽었으면 세션을 못 잇는다.
        5. 새 클레임과 새 refresh 엔티티를 세운다.
        6. 옛 행 폐기 + 새 행 삽입을 **한 트랜잭션**으로 돌린다.
        7. 그 뒤에 서명한다 — DB 를 쥔 채 서명하면 창만 길어진다.

        Args:
            refresh_token: 클라이언트가 보관하던 refresh 토큰 원문.
        Returns:
            새 access/refresh 쌍. 옛 refresh 는 이미 못 쓴다.
        Raises:
            AppException: 위조·불일치면 `AUTH_TOKEN_INVALID`, 이미 폐기됐으면
                `AUTH_REFRESH_TOKEN_REVOKED`, 만료면 `AUTH_TOKEN_EXPIRED`. 소속이 없거나
                열 수 없는 상태면 게이트가 던진다.
        """
        now = self.clock()
        # 1 위조·만료 판정은 토큰 어댑터 뒤에 있다. 여기는 환원된 클레임만 받는다.
        claims = self.token_service.verify_refresh_token(refresh_token)
        row = self.auth_repository.find(claims.token_id)
        # 2 대조는 엔티티가 진다(`RefreshToken.matches`) — 로그아웃 경로와 같은 판정이라
        #   원시 비교로 두 벌 적으면 한쪽만 느슨해진다.
        if row is None or not row.matches(token_id=claims.token_id, member_id=claims.member_id):
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)
        # 3 폐기된 토큰의 재사용은 탈취 정황이다. token_id 는 지문으로만 남긴다 —
        #   로그가 토큰 재발급의 재료가 되면 안 된다.
        if row.is_revoked():
            logger.warning(
                "폐기된 refresh 토큰 재사용 감지",
                extra={
                    "_obs": {
                        "event": "auth_token_reuse",
                        "log_group": "security",
                        "payload": {
                            "member_id": str(claims.member_id),
                            "token_id_hash": token_id_hash(claims.token_id),
                        },
                    }
                },
            )
            raise AppException(AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED)
        if row.is_expired(now):
            raise AppException(AuthErrorCode.AUTH_TOKEN_EXPIRED)

        # 4 토큰이 멀쩡해도 소속이 죽었으면 세션을 못 잇는다. 판정은 게이트가 진다.
        context = ensure_session_context_allowed(
            self.auth_queries.find_active_membership_context_by_member_id(claims.member_id)
        )
        # 5 만료 시각은 엔티티가 산정하고(`now + ttl`) 클레임이 그 값을 받아 쓴다. 두 자리에서
        #   각자 더하면 서명된 `exp` 와 저장된 행이 갈릴 수 있다.
        access_claims = AccessTokenClaims(
            member_id=context.member.id,
            store_id=context.store.id,
            store_role=context.membership.store_role,
            expires_at=now + self.access_token_ttl,
        )
        next_token = RefreshToken.issue(
            id=self.token_id_factory(),
            member_id=context.member.id,
            now=now,
            ttl=self.refresh_token_ttl,
        )
        refresh_claims = RefreshTokenClaims(
            token_id=next_token.id,
            member_id=next_token.member_id,
            expires_at=next_token.expires_at,
        )
        # 6 **되돌릴 수 없는 지점이다.** 갈리면 폐기만 커밋돼 세션이 유실되거나, 반대로 활성
        #   토큰이 둘이 되려다 `uq_refresh_tokens_active_member` 에서 터진다.
        #
        #   3 의 `is_revoked()` 검사와 여기 사이가 재사용 탐지의 창인데, 그 창을 U 슬롯이
        #   닫는다: `SELECT … FOR UPDATE` 로 잠근 **뒤** 최신 커밋본으로 복원하므로, 경쟁하는
        #   회전 둘 중 나중 것은 폐기된 엔티티를 보고 `revoke_for_rotation` 이 거절한다
        #   (구 `rotate` 의 CAS 와 같은 보장).
        #
        #   NOTE `revoke` 를 쓰면 안 된다 — 그쪽은 조용히 멱등이라 이미 폐기된 토큰의 재사용이
        #   성공하고, 훔친 refresh 가 영원히 새 세션을 얻는다.
        with self.unit_of_work:
            self.auth_repository.update(
                claims.token_id,
                lambda token: token.revoke_for_rotation(now=now),
            )
            self.auth_repository.create(next_token)
        # 7 서명은 트랜잭션 밖이다.
        return RefreshTokenResult(
            access_token=self.token_service.issue_access_token(access_claims),
            refresh_token=self.token_service.issue_refresh_token(refresh_claims),
        )
