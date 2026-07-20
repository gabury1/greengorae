#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/auth]
# 왜 이 레이어인가: refresh 토큰 회전(rotation)이라는 하나의 유스케이스를 조율한다 —
#   verify→검증(폐기/만료/소유주 확인)→멤버십 컨텍스트 조회→새 access/refresh 클레임 생성→저장소 회전.
#   토큰 서명·저장 같은 실제 I/O는 전부 포트(TokenIssuer/Verifier, AuthRepository)에 위임하고,
#   자신은 어느 포트를 어떤 순서로 부를지만 결정한다. 규칙 판정은 도메인 클레임/에러코드에 얹혀 있고 직접 인프라를 만지지 않는다.
# 의존 규칙: application → (ports · domain)만. adapters·fastapi·sqlalchemy·crypto 저장소 직접 import 금지.
# 경계 점검: ✅ import가 app.core.ports.*(계약)와 app.common.error(크로스커팅), 표준 hashlib/uuid뿐 —
#   구체 어댑터·DB·HTTP를 직접 참조하지 않고 repository/token_service는 생성자 주입 포트 타입으로만 다룬다.
#═══════════════════════════════════════════════════════
import hashlib
import logging
from uuid import uuid4

from app.common.clock import utc_now
from app.common.error import AppException, AuthErrorCode
from app.core.application.auth.helpers.token_issuing import (
    ACCESS_TOKEN_TTL,
    REFRESH_TOKEN_TTL,
)
from app.core.domain.services.auth_policy import (
    ensure_session_context_allowed,
)
from app.core.ports.auth_repository import AuthRepository
from app.core.ports.auth_token import (
    AccessTokenClaims,
    RefreshTokenClaims,
    TokenIssuer,
    TokenVerifier,
)

logger = logging.getLogger(__name__)


def _token_id_hash(token_id) -> str:
    """token_id 원문 대신 SHA-256 앞 16자리만 남긴다(감사 상관관계용, 역추적 불가)."""
    return hashlib.sha256(str(token_id).encode()).hexdigest()[:16]


class RefreshTokenUsecase:
    """
    refresh 토큰을 검증·회전하여 새 access/refresh 쌍을 발급하는 유스케이스.

    핵심 책임: 제출된 refresh 토큰의 유효성(위조/폐기/만료/소유주 일치)을 판정하고,
    통과 시 기존 토큰을 폐기·신규 토큰으로 교체(rotation)한 뒤 새 토큰 쌍을 돌려준다.
    주요 협력자:
      - TokenVerifier/TokenIssuer 포트: refresh 검증 및 access/refresh 서명 발급.
      - AuthRepository 포트: refresh 토큰 조회·회전, 멤버 활성 멤버십 컨텍스트 조회.
      - current_session 헬퍼: 의존성 검사·시각·TTL·세션 컨텍스트 허용 판정 공유.
    시간/토큰ID/TTL은 생성자로 주입돼 테스트에서 결정적으로 고정 가능하다.
    """

    def __init__(
        self,
        auth_repository: AuthRepository,
        token_service: TokenIssuer | TokenVerifier,
        *,
        clock=utc_now,
        token_id_factory=uuid4,
        access_token_ttl=ACCESS_TOKEN_TTL,
        refresh_token_ttl=REFRESH_TOKEN_TTL,
    ):
        """refresh 회전에 필요한 저장소·토큰 서비스 포트와 시간·토큰ID·TTL 값을 주입받아 보관한다."""
        self.auth_repository = auth_repository
        self.token_service = token_service
        self.clock = clock
        self.token_id_factory = token_id_factory
        self.access_token_ttl = access_token_ttl
        self.refresh_token_ttl = refresh_token_ttl

    # req 는 원시값으로 받는다(HTTP DTO 를 모른다) — 라우터가 request.refresh_token 을 풀어 넘긴다.
    def execute(self, refresh_token):
        """제출된 refresh 토큰을 검증·회전해 새 access/refresh 쌍을 발급한다."""
        now = self.clock()
        claims = self.token_service.verify_refresh_token(refresh_token)
        row = self.auth_repository.find_refresh_token(claims.token_id)
        # 저장소에 없거나 id·소유주가 클레임과 어긋나면 위조/불일치로 간주해 무효.
        if row is None or row.id != claims.token_id or row.member_id != claims.member_id:
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)
        if row.revoked_at is not None:
            # 이미 폐기된 토큰의 재사용 = 탈취 정황. security 로그로 남기되 token_id는 해시로만.
            logger.warning(
                "폐기된 refresh 토큰 재사용 감지",
                extra={"_obs": {
                    "event": "auth_token_reuse",
                    "log_group": "security",
                    "payload": {
                        "member_id": str(claims.member_id),
                        "token_id_hash": _token_id_hash(claims.token_id),
                    },
                }},
            )
            raise AppException(AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED)
        if row.expires_at <= now:
            raise AppException(AuthErrorCode.AUTH_TOKEN_EXPIRED)

        # 토큰이 유효해도 멤버십이 비활성이면 세션 재발급 불가 — 컨텍스트 허용 판정에 위임.
        context = ensure_session_context_allowed(
            self.auth_repository.find_active_membership_context_by_member_id(claims.member_id)
        )
        next_token_id = self.token_id_factory()
        access_claims = AccessTokenClaims(
            member_id=context.member.id,
            store_id=context.store.id,
            store_role=context.membership.store_role,
            expires_at=now + self.access_token_ttl,
        )
        refresh_claims = RefreshTokenClaims(
            token_id=next_token_id,
            member_id=context.member.id,
            expires_at=now + self.refresh_token_ttl,
        )
        # rotation: 옛 token_id를 새 token_id로 원자적 교체(재사용 탐지가 성립하도록 옛 것 폐기).
        self.auth_repository.rotate_refresh_token(
            claims.token_id,
            refresh_claims.token_id,
            refresh_claims.member_id,
            refresh_claims.expires_at,
        )
        return {
            "access_token": self.token_service.issue_access_token(access_claims),
            "refresh_token": self.token_service.issue_refresh_token(refresh_claims),
        }
