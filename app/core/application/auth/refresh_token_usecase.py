"""application · Usecase — 제출된 refresh 토큰을 회전해 새 세션 토큰쌍을 낸다.

이 파일이 지는 것은 **어느 실패에 무엇을 던지고 무엇을 남기나**의 순서다. 발급도 저장도
여기 없다 — 회전 자체는 발급 서비스가, 폐기와 삽입을 한 덩어리로 묶는 일은 저장소가 진다.

- 검증 → 대조 → 폐기·만료 갈래 → 소속 조회 → 회전 위임.
- 판정은 짓지 않는다. 위조 대조는 `RefreshToken.matches`, 폐기·만료는 그 엔티티의 술어,
  세션 허용은 `SessionTokenService` 가 부르는 게이트가 진다.
- 트랜잭션을 열지 않는다. 폐기+삽입은 저장 불변식이라 `RefreshTokenRepository.rotate_active` 가 진다.
- NOTE **폐기와 만료를 `is_usable(now)` 하나로 접지 마라.** 폐기는 탈취 정황이라 security
  로그를 남기고 `AUTH_REFRESH_TOKEN_REVOKED` 를, 만료는 그냥 `AUTH_TOKEN_EXPIRED` 를 준다.
  접으면 재사용 탐지 로그가 사라진다.
- NOTE **사전 검사는 저장소의 거절과 두 벌이 아니다.** 여기 `is_revoked()` 는 순차 재사용을
  잡아 **로그를 남기려고** 있고, 저장소의 `revoke_for_rotation` 은 동시 경쟁을 잡는다.
  둘의 사정거리가 다르다 — 앞의 것만 있으면 경쟁에서 새고, 뒤의 것만 있으면 탈취가 로그에
  안 남는다.
"""

import logging
from datetime import datetime
from typing import Callable

from pydantic import BaseModel

from app.common.clock import utc_now
from app.common.error import AppException, AuthErrorCode
from app.core.application.auth.helpers.token_audit import token_id_hash
from app.core.domain.services.auth.session_token_service import SessionTokenService
from app.core.ports.queries.session_queries import SessionQueries
from app.core.ports.repositories.refresh_token_repository import RefreshTokenRepository
from app.core.ports.external.auth_token import TokenVerifier

logger = logging.getLogger(__name__)


class RefreshTokenResult(BaseModel):
    """회전으로 새로 나온 토큰쌍. 옛 refresh 는 이 응답이 나가는 시점에 이미 폐기됐다."""

    access_token: str  # 15분. 매장·역할이 클레임에 박혀 있다
    refresh_token: str  # 60일. 다음 회전까지 클라이언트가 보관하는 값


class RefreshTokenUsecase:
    def __init__(
        self,
        refresh_token_repository: RefreshTokenRepository,
        session_queries: SessionQueries,
        token_verifier: TokenVerifier,
        session_token_service: SessionTokenService,
        *,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 사전 검사(폐기·만료 갈래)에만 쓴다. 회전 자체의 쓰기는 발급 서비스 뒤에 있다.
        self.refresh_token_repository = refresh_token_repository
        self.session_queries = session_queries
        # 검증만 받는다. 발급은 서비스가 지므로 `TokenIssuer` 는 여기 오지 않는다.
        self.token_verifier = token_verifier
        self.session_token_service = session_token_service
        # 시각만 주입한다 — TTL·id 팩토리는 발급 서비스의 정책이라 그쪽 생성자가 진다.
        self.clock = clock

    def execute(self, *, refresh_token: str) -> RefreshTokenResult:
        """제출된 refresh 토큰을 회전해 새 토큰쌍을 낸다. 옛 토큰은 그 자리에서 폐기된다.

        1. 토큰을 검증해 클레임으로 환원하고, 그 id 로 저장된 행을 읽는다.
        2. 행이 없거나 id·소유주가 클레임과 어긋나면 위조로 보고 거절한다.
        3. 폐기됐으면 탈취 정황이라 security 로그를 남기고 거절한다.
        4. 만료됐으면 로그 없이 거절한다 — 수명이 다한 것과 탈취는 다르다.
        5. 그 회원의 소속을 조회한다.
        6. 회전을 발급 서비스에 맡긴다 — 게이트·발급·저장이 그 뒤에 있다.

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
        claims = self.token_verifier.verify_refresh_token(refresh_token)
        row = self.refresh_token_repository.find(claims.token_id)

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

        # 4 만료는 탈취가 아니라 그냥 수명이 다한 것이다. 로그를 남기지 않는다.
        if row.is_expired(now):
            raise AppException(AuthErrorCode.AUTH_TOKEN_EXPIRED)

        # 5 소속 조회는 여기서 하고, 그것을 열어도 되는지는 서비스의 게이트가 본다.
        context = self.session_queries.find_first_store_session_context(claims.member_id)

        # 6 **되돌릴 수 없는 지점이다.** 옛 행 폐기와 새 행 삽입이 저장소 안에서 한 덩어리로
        #   돌고, 3 의 사전 검사와 여기 사이의 창은 U 슬롯의 `FOR UPDATE` 가 닫는다.
        tokens = self.session_token_service.rotate_session(
            context,
            old_token_id=claims.token_id,
            now=now,
        )

        return RefreshTokenResult(
            access_token=tokens.access_token,
            refresh_token=tokens.refresh_token,
        )
