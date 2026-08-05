"""application · Usecase — 서버가 쥔 세션을 끊어 로그아웃을 확정한다.

클라이언트가 토큰을 버리는 것만으로는 세션이 안 끝난다. 훔친 refresh 가 남아 있으면 계속
새 세션을 얻으므로, **서버 쪽 행을 폐기하는 것**이 실제 로그아웃이다.

- 검증 → 대조 → 아직 폐기 전이면 폐기 → 감사.
- 판정은 짓지 않는다. 대조는 `RefreshToken.matches`, 멱등은 `revoke` 의 가드가 진다 —
  중복 호출이 실패로 보이면 클라이언트가 로그아웃을 못 끝낸다.
- 트랜잭션을 열지 않는다. 쓰기가 U 슬롯 하나뿐이라 그 슬롯이 곧 경계다.
- NOTE **만료를 거절하지 않는다**(은수 결정, 2026-08-05). 멱등을 내세우면서 만료만 실패로
  돌려주면 사용자는 "로그아웃하려는데 못 한다"를 받는다. 만료 행도 `revoked_at` 이 비어
  있으면 활성 슬롯을 차지하므로 그냥 폐기한다.
  그런 행이 있나: `SELECT count(*) FROM refresh_tokens WHERE revoked_at IS NULL AND expires_at <= now();`
- NOTE `find` 와 `update` 사이는 트랜잭션이 갈린다. 그 창에서 행이 사라지면 U 가 부재를
  예외로 만드는데 코드가 `find` 부재와 같아 응답 계약은 그대로다 — 행을 지우는 코드가
  없어 도달 경로도 없다.
"""

import logging
from datetime import datetime
from typing import Callable

from pydantic import BaseModel

from app.common.error import AppException, AuthErrorCode
from app.common.clock import utc_now
from app.core.application.auth.helpers.token_audit import token_id_hash
from app.core.ports.repositories.refresh_token_repository import RefreshTokenRepository
from app.core.ports.external.auth_token import TokenVerifier

logger = logging.getLogger(__name__)


class LogoutResult(BaseModel):
    """로그아웃 확정. 값이 하나뿐인 것은 폐기 시각·상태를 밖에 알릴 이유가 없어서다."""

    logged_out: bool  # 언제나 참이다. 실패는 예외로 나가지 이 값으로 나가지 않는다


class LogoutUsecase:
    def __init__(
        self,
        refresh_token_repository: RefreshTokenRepository,
        token_verifier: TokenVerifier,
        *,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.refresh_token_repository = refresh_token_repository
        self.token_verifier = token_verifier
        # 폐기 시각이 비결정적이라 주입받는다 — 테스트가 그 값을 고정할 손잡이다.
        self.clock = clock

    def execute(self, *, refresh_token: str) -> LogoutResult:
        """제출된 refresh 토큰의 서버측 행을 폐기한다. 두 번 불러도 안전하다.

        1. 토큰을 검증해 클레임으로 환원하고, 그 id 로 저장된 행을 읽는다.
        2. 행 존재와 소유주를 대조한다. 어긋나면 사유를 가리지 않고 거절한다.
        3. 아직 폐기 전이면 폐기한다 — 이미 폐기됐으면 건너뛴다(멱등).
        4. 감사에 남긴다. 3 을 건너뛴 호출도 남긴다.

        Args:
            refresh_token: 클라이언트가 보관하던 refresh 토큰 원문.
        Returns:
            언제나 `logged_out=True`. 실패는 전부 예외로 나간다.
        Raises:
            AppException: 위조·불일치면 `AUTH_TOKEN_INVALID`.
        """
        now = self.clock()

        # 1 위조·만료 판정은 토큰 어댑터 뒤에 있다. 여기는 환원된 클레임만 받는다.
        claims = self.token_verifier.verify_refresh_token(refresh_token)
        row = self.refresh_token_repository.find(claims.token_id)

        # 2 사유를 가리지 않는 것은 정보 노출을 줄이려는 것이다 — "그 토큰은 있는데 주인이
        #   다르다"를 알려 주면 대조 자체가 탐색 도구가 된다.
        #   NOTE `token_id` 비교를 잉여로 읽지 마라 — 오늘 구현이 `WHERE id` 일 뿐,
        #   포트 계약은 반환 행의 id 를 약속하지 않는다(`RefreshTokenRepository.find`).
        if row is None or not row.matches(token_id=claims.token_id, member_id=claims.member_id):
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)

        # 3 U 가 갱신된 엔티티를 돌려주지만 쓰지 않는다 — 응답이 고정이라 실을 자리가 없다.
        if not row.is_revoked():
            self.refresh_token_repository.update(claims.token_id, lambda token: token.revoke(now=now))

        # 4 **폐기를 건너뛴 호출도 남긴다**(은수 결정, 2026-08-05). 감사는 저장소가 무엇을
        #   바꿨나가 아니라 누가 무엇을 요구했나의 기록이다.
        logger.info(
            "로그아웃",
            extra={
                "_obs": {
                    "event": "auth_logout",
                    "log_group": "audit",
                    "payload": {
                        "member_id": str(claims.member_id),
                        "token_id_hash": token_id_hash(claims.token_id),
                    },
                }
            },
        )
        return LogoutResult(logged_out=True)
