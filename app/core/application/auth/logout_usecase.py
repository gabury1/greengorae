#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/auth]
# 왜 이 레이어인가: 로그아웃 유스케이스를 '조율'한다 — 토큰 검증(TokenVerifier 포트)과
#   리프레시 토큰 조회·폐기(AuthRepository 포트)를 순서대로 엮어 하나의 시나리오를 완성한다.
#   자기 비즈니스 규칙(만료·소유자 판정)은 얇게 흐름 제어로만 쓰고, DB·JWT 같은 실제 I/O는
#   전부 포트 경유라 직접 하지 않는다. driving측 호출과 도메인/인프라 사이의 조정자.
# 의존 규칙: application → ports·domain 만 의존. adapters·fastapi·sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import는 common(에러), 같은 application 헬퍼, ports(AuthRepository·TokenVerifier)뿐.
#   구체 어댑터/프레임워크 참조 0, 모든 인프라 접근이 포트 인터페이스로 주입돼 방향 정상.
#═══════════════════════════════════════════════════════
"""로그아웃 유스케이스.

목적: 리프레시 토큰을 검증하고 서버측 세션(리프레시 토큰 행)을 폐기(revoke)해 로그아웃을 확정한다.
핵심 책임:
  - 토큰 위조/불일치/만료를 판정해 부적합 요청을 거른다.
  - 아직 살아있는 토큰만 revoke 하고, 감사 로그를 남긴다(멱등: 이미 폐기됐으면 재폐기 안 함).
주요 협력자:
  - TokenVerifier 포트: 리프레시 토큰 서명·클레임 검증.
  - AuthRepository 포트: 토큰 행 조회·폐기(driven 어댑터가 실제 DB로 구현).
  - clock: 시간 의존을 인자로 주입(테스트 고정용).
"""

import hashlib
import logging

from app.common.error import AppException, AuthErrorCode
from app.core.application.auth.current_session import require_dependencies, utc_now
from app.core.ports.auth_repository import AuthRepository
from app.core.ports.auth_token import TokenVerifier

logger = logging.getLogger(__name__)


def _token_id_hash(token_id) -> str:
    """token_id 원문 대신 SHA-256 앞 16자리만 남긴다(감사 상관관계용, 역추적 불가)."""
    return hashlib.sha256(str(token_id).encode()).hexdigest()[:16]


class LogoutUsecase:
    def __init__(
        self,
        repository: AuthRepository | None = None,
        token_verifier: TokenVerifier | None = None,
        *,
        clock=utc_now,
    ):
        # 포트를 생성자 주입으로 받는다(의존성 역전) — 구체 구현은 배선 레이어가 결정.
        self.repository = repository
        self.token_verifier = token_verifier
        self.clock = clock

    # req 는 원시값으로 받는다(HTTP DTO 를 모른다) — 라우터가 request.refresh_token 을 풀어 넘긴다.
    def execute(self, refresh_token):
        # 주입 누락 방어: 포트가 None인 채 호출되면 여기서 즉시 실패시킨다.
        require_dependencies(self.repository, self.token_verifier)

        now = self.clock()
        claims = self.token_verifier.verify_refresh_token(refresh_token)
        row = self.repository.find_refresh_token(claims.token_id)
        # 삼중 대조: 행 존재 + id 일치 + 소유자(member_id) 일치. 하나라도 어긋나면
        # 토큰 위조·바꿔치기로 보고 INVALID(정보 노출 최소화 위해 사유 구분 안 함).
        if row is None or row.id != claims.token_id or row.member_id != claims.member_id:
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)
        if row.expires_at <= now:
            raise AppException(AuthErrorCode.AUTH_TOKEN_EXPIRED)
        # 멱등 보장: 이미 폐기된 토큰이면 재폐기 생략 — 로그아웃 중복 호출을 안전하게 흡수.
        if row.revoked_at is None:
            self.repository.revoke_refresh_token(claims.token_id)
        logger.info(
            "로그아웃",
            extra={"_obs": {
                "event": "auth_logout",
                "log_group": "audit",
                "payload": {
                    "member_id": str(claims.member_id),
                    "token_id_hash": _token_id_hash(claims.token_id),
                },
            }},
        )
        return {"logged_out": True}
