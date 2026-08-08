"""토큰 발급기(TokenIssuer)·검증기(TokenVerifier)의 도메인측 계약 포트."""

from typing import Protocol, runtime_checkable

# 토큰 클레임 값객체의 정본은 app.core.ports.contracts.token 이고, 포트엔 발급/검증 Protocol 만 남기고
# 클레임은 여기서 재수출만 한다(기존 `from app.core.ports.external.auth_token import AccessTokenClaims` 호환).
from app.core.ports.contracts.token import (
    AccessTokenClaims as AccessTokenClaims,
    JoinStoreTokenClaims as JoinStoreTokenClaims,
    RefreshTokenClaims as RefreshTokenClaims,
)


@runtime_checkable
class TokenIssuer(Protocol):
    # 발급 전용 포트 — 검증과 분리해, 발급만 하는 곳이 verify 의존을 지지 않게 한다.
    def issue_access_token(self, claims: AccessTokenClaims) -> str: ...

    def issue_refresh_token(self, claims: RefreshTokenClaims) -> str: ...

    def issue_join_store_token(self, claims: JoinStoreTokenClaims) -> str: ...


@runtime_checkable
class TokenVerifier(Protocol):
    # 검증 전용 포트 — 문자열 토큰을 다시 클레임 값객체로 복원(위조/만료 판정은 구현체 책임).
    def verify_access_token(self, token: str) -> AccessTokenClaims:
        """Raises:
        AppException: 토큰 구조·서명·타입이 기대와 다르거나(변조 의심) 복원한
            필드가 클레임 형태(UUID 등)에 안 맞으면 AuthErrorCode.AUTH_TOKEN_INVALID.
            구조·서명·타입은 정상인데 만료 시각이 지났으면
            AuthErrorCode.AUTH_TOKEN_EXPIRED.
        """
        ...

    def verify_refresh_token(self, token: str) -> RefreshTokenClaims:
        """Raises:
        AppException: verify_access_token과 동일한 조건 — 위조 의심이면
            AuthErrorCode.AUTH_TOKEN_INVALID, 만료됐으면
            AuthErrorCode.AUTH_TOKEN_EXPIRED.
        """
        ...

    def verify_join_store_token(self, token: str) -> JoinStoreTokenClaims:
        """Raises:
        AppException: verify_access_token과 동일한 조건 — 위조 의심이면
            AuthErrorCode.AUTH_TOKEN_INVALID, 만료됐으면
            AuthErrorCode.AUTH_TOKEN_EXPIRED.
        """
        ...
