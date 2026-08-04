import hashlib
import logging
from uuid import uuid4

from app.common.clock import utc_now
from app.common.error import AppException, AuthErrorCode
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
      - AuthRepository 포트: refresh 토큰 조회(R) · 폐기(U) · 새 행(C).
      - UnitOfWork 포트: 폐기와 새 행을 한 트랜잭션으로 묶는 경계.
      - AuthQueries 포트: 멤버 활성 멤버십 컨텍스트 조회.
      - current_session 헬퍼: 의존성 검사·시각·TTL·세션 컨텍스트 허용 판정 공유.
    시간/토큰ID/TTL은 생성자로 주입돼 테스트에서 결정적으로 고정 가능하다.

    ⚠️ **회전이 원자 `AuthRepository.rotate` 였던 자리다**(2026-08-02 전환). 그 슬롯은
    `WHERE id = :old AND revoked_at IS NULL` 조건부 UPDATE 의 rowcount 로 재사용을
    판정했는데, 그 SQL arm 이 `RefreshToken.revoke` 의 멱등 가드를 **복제**하고 있었다.
    지금은 판정이 엔티티(`revoke_for_rotation`)로, 원자성이 `UnitOfWork` 로 갈린다 —
    CAS 가 주던 "판정과 폐기 사이에 창이 없다"는 U 슬롯의 `FOR UPDATE` 가 진다.
    """

    def __init__(
        self,
        auth_repository: AuthRepository,
        auth_queries: AuthQueries,
        token_service: TokenIssuer | TokenVerifier,
        unit_of_work: UnitOfWork,
        *,
        clock=utc_now,
        token_id_factory=uuid4,
        access_token_ttl=ACCESS_TOKEN_TTL,
        refresh_token_ttl=REFRESH_TOKEN_TTL,
    ):
        """refresh 회전에 필요한 저장소·조회·토큰 서비스·트랜잭션 경계 포트와 시간·토큰ID·TTL 값을 주입받아 보관한다."""
        self.auth_repository = auth_repository
        self.auth_queries = auth_queries
        self.token_service = token_service
        self.unit_of_work = unit_of_work
        self.clock = clock
        self.token_id_factory = token_id_factory
        self.access_token_ttl = access_token_ttl
        self.refresh_token_ttl = refresh_token_ttl

    # req 는 원시값으로 받는다(HTTP DTO 를 모른다) — 라우터가 request.refresh_token 을 풀어 넘긴다.
    def execute(self, *, refresh_token: str):
        """제출된 refresh 토큰을 검증·회전해 새 access/refresh 쌍을 발급한다."""
        now = self.clock()
        claims = self.token_service.verify_refresh_token(refresh_token)
        row = self.auth_repository.find(claims.token_id)
        # 저장소에 없거나 id·소유주가 클레임과 어긋나면 위조/불일치로 간주해 무효.
        # 대조는 엔티티가 진다(`RefreshToken.matches`) — 로그아웃 경로와 같은 판정이다.
        if row is None or not row.matches(token_id=claims.token_id, member_id=claims.member_id):
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)
        # ⚠️ 폐기·만료를 `is_usable(now)` 하나로 접지 마라 — 두 갈래의 결과가 다르다.
        # 폐기는 탈취 정황이라 security 로그를 남기고 REVOKED 를, 만료는 그냥 EXPIRED 를
        # 준다. 접으면 재사용 탐지 로그가 사라진다.
        if row.is_revoked():
            # 이미 폐기된 토큰의 재사용 = 탈취 정황. security 로그로 남기되 token_id는 해시로만.
            logger.warning(
                "폐기된 refresh 토큰 재사용 감지",
                extra={
                    "_obs": {
                        "event": "auth_token_reuse",
                        "log_group": "security",
                        "payload": {
                            "member_id": str(claims.member_id),
                            "token_id_hash": _token_id_hash(claims.token_id),
                        },
                    }
                },
            )
            raise AppException(AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED)
        if row.is_expired(now):
            raise AppException(AuthErrorCode.AUTH_TOKEN_EXPIRED)

        # 토큰이 유효해도 멤버십이 비활성이면 세션 재발급 불가 — 컨텍스트 허용 판정에 위임.
        context = ensure_session_context_allowed(
            self.auth_queries.find_active_membership_context_by_member_id(claims.member_id)
        )
        access_claims = AccessTokenClaims(
            member_id=context.member.id,
            store_id=context.store.id,
            store_role=context.membership.store_role,
            expires_at=now + self.access_token_ttl,
        )
        # 만료 시각은 엔티티가 산정한다(`now + ttl`) — 클레임이 그 값을 받아 쓴다.
        # 두 자리에서 각자 더하면 서명된 `exp` 와 저장된 행이 갈릴 수 있다.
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
        # rotation: 옛 행을 폐기하고 새 행을 넣는다 — **한 트랜잭션**이다. 갈리면 폐기만
        # 커밋되고 새 토큰은 없는 세션 유실이 되거나, 반대로 활성 토큰이 둘이 되려다
        # `uq_refresh_tokens_active_member` 에서 터진다.
        #
        # 위 `is_revoked()` 검사와 여기 사이가 재사용 탐지의 창인데, 그 창을 U 슬롯이
        # 닫는다: `SELECT … FOR UPDATE` 로 잠근 **뒤** 최신 커밋본으로 복원하므로,
        # 경쟁하는 회전 둘 중 나중 것은 폐기된 엔티티를 보고 `revoke_for_rotation` 이
        # `AUTH_REFRESH_TOKEN_REVOKED` 로 거절한다(구 `rotate` 의 CAS 와 같은 보장).
        # ⚠️ `revoke` 를 쓰면 안 된다 — 그쪽은 조용히 멱등이라 이미 폐기된 토큰의 재사용이
        # 성공하고, 훔친 refresh 가 영원히 새 세션을 얻는다.
        with self.unit_of_work:
            self.auth_repository.update(
                claims.token_id,
                lambda token: token.revoke_for_rotation(now=now),
            )
            self.auth_repository.create(next_token)
        return {
            "access_token": self.token_service.issue_access_token(access_claims),
            "refresh_token": self.token_service.issue_refresh_token(refresh_claims),
        }
