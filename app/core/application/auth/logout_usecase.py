"""리프레시 토큰을 검증하고 서버측 세션(리프레시 토큰 행)을 폐기(revoke)해 로그아웃을 확정하는 유스케이스."""

import hashlib
import logging

from app.common.error import AppException, AuthErrorCode
from app.common.clock import utc_now
from app.core.ports.repositories.auth_repository import AuthRepository
from app.core.ports.external.auth_token import TokenVerifier

logger = logging.getLogger(__name__)


def _token_id_hash(token_id) -> str:
    """token_id 원문 대신 SHA-256 앞 16자리만 남긴다(감사 상관관계용, 역추적 불가)."""
    return hashlib.sha256(str(token_id).encode()).hexdigest()[:16]


class LogoutUsecase:
    def __init__(
        self,
        auth_repository: AuthRepository,
        token_verifier: TokenVerifier,
        *,
        clock=utc_now,
    ):
        """로그아웃에 필요한 저장소·토큰 검증기 포트와 시간(clock)을 주입받아 보관한다."""
        # 포트를 생성자 주입으로 받는다(의존성 역전) — 구체 구현은 배선 레이어가 결정.
        self.auth_repository = auth_repository
        self.token_verifier = token_verifier
        self.clock = clock

    # req 는 원시값으로 받는다(HTTP DTO 를 모른다) — 라우터가 request.refresh_token 을 풀어 넘긴다.
    def execute(self, *, refresh_token: str):
        """리프레시 토큰을 검증하고 아직 살아있으면 폐기해 로그아웃을 확정한다(멱등)."""
        now = self.clock()
        claims = self.token_verifier.verify_refresh_token(refresh_token)
        row = self.auth_repository.find(claims.token_id)
        # 삼중 대조: 행 존재 + id 일치 + 소유자(member_id) 일치. 하나라도 어긋나면
        # 토큰 위조·바꿔치기로 보고 INVALID(정보 노출 최소화 위해 사유 구분 안 함).
        # 뒤의 둘은 엔티티가 진다(`RefreshToken.matches`) — 같은 대조가 재발급 경로에도
        # 있어서, 원시 비교로 두 벌 적으면 한쪽만 느슨해진다.
        if row is None or not row.matches(token_id=claims.token_id, member_id=claims.member_id):
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)
        if row.is_expired(now):
            raise AppException(AuthErrorCode.AUTH_TOKEN_EXPIRED)
        # 멱등 보장: 이미 폐기된 토큰이면 재폐기 생략 — 로그아웃 중복 호출을 안전하게 흡수.
        #
        # U 슬롯이 갱신된 엔티티를 돌려주지만 **여기서 그 반환을 쓰지 않는다** — 응답은
        # `{"logged_out": True}` 고정이라 폐기 시각도 상태도 wire 에 안 실린다. 그래도
        # 포트가 `-> None` 이 아닌 이유는 U 반환형이 전 도메인 공통 계약이기 때문이다.
        #
        # ⚠️ 위 `find` 와 이 `update` 사이는 트랜잭션이 갈린다. 그 창에서 행이 사라지면
        # U 는 부재를 예외로 만든다(구 `revoke_refresh_token` 은 0행을 조용히 삼켰다).
        # 코드는 `find` 가 None 일 때와 같은 AUTH_TOKEN_INVALID 라 응답 계약은 그대로다.
        # `refresh_tokens` 에서 행을 지우는 코드가 오늘 없어 도달 경로도 없다.
        if not row.is_revoked():
            self.auth_repository.update(claims.token_id, lambda token: token.revoke(now=now))
        logger.info(
            "로그아웃",
            extra={
                "_obs": {
                    "event": "auth_logout",
                    "log_group": "audit",
                    "payload": {
                        "member_id": str(claims.member_id),
                        "token_id_hash": _token_id_hash(claims.token_id),
                    },
                }
            },
        )
        return {"logged_out": True}
