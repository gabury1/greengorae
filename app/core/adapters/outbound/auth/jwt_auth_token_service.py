#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Adapters · Outbound(driven)   [폴더: adapters/outbound/auth]
# 왜 이 레이어인가: auth_token 포트가 정의한 토큰 발급/검증 계약을,
#   실제 인프라(HMAC-SHA256 + base64url JWT 직접 구현)로 '구현'하는 driven 어댑터다.
#   비즈니스 규칙이 아니라 "밖으로 나가는 기술 구현"(암호 서명·인코딩)이 본체이므로 outbound.
#   application은 이 구체클래스가 아니라 포트 타입에 의존하고, DI 배선에서 이게 주입된다.
# 의존 규칙: adapters → (ports·domain) 방향만 허용. 안쪽(application/domain)을 구현·보조하되
#   안쪽이 이 어댑터를 import해선 안 됨(의존성 역전의 바깥쪽 끝).
# 경계 점검: ✅ import가 app.common(크로스커팅)과 app.core.ports.auth_token(포트 계약)뿐이다.
#   포트가 정의한 값객체(AccessTokenClaims 등)만 주고받고, application/adapters 안쪽을 역참조하지 않는다.
#   외부 의존(hashlib/hmac/base64/json)은 전부 stdlib 인프라라 outbound 어댑터에 위치가 맞다.
#═══════════════════════════════════════════════════════
"""JWT 기반 인증 토큰 발급/검증 outbound 어댑터.

목적: `app.core.ports.auth_token`이 요구하는 토큰 서비스 계약을, 외부 JWT 라이브러리
      없이 stdlib(hmac·hashlib·base64·json)만으로 HS256 JWT를 직접 조립해 구현한다.
핵심 책임:
  - access / refresh / join_store 3종 토큰의 발급(issue_*)과 검증(verify_*).
  - 서명 검증·alg/typ 확인·token_type 일치·만료(exp) 검사까지의 무결성 게이트.
주요 협력자:
  - 포트 값객체: AccessTokenClaims / RefreshTokenClaims / JoinStoreTokenClaims (ports.auth_token).
  - 오류 계약: AppException + AuthErrorCode (app.common.error) — 실패를 도메인 에러코드로 번역.
"""

import base64
import hashlib
import hmac
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.common.error import AppException, AuthErrorCode
from app.core.ports.auth_token import (
    AccessTokenClaims,
    JoinStoreTokenClaims,
    RefreshTokenClaims,
)


class JwtAuthTokenService:
    def __init__(self, secret_key: str, algorithm: str = "HS256"):
        # HS256만 지원: 다른 alg나 빈 secret이면 토큰을 안전히 만들 수 없으니
        # 요청 시점이 아닌 '배선 시점'에 설정 오류로 즉시 거부(fail-fast).
        if algorithm != "HS256":
            raise AppException(AuthErrorCode.AUTH_CONFIG_NOT_READY)
        if not secret_key:
            raise AppException(AuthErrorCode.AUTH_CONFIG_NOT_READY)
        self._secret_key = secret_key
        self._algorithm = algorithm

    def issue_access_token(self, claims: AccessTokenClaims) -> str:
        # 토큰별로 payload 스키마가 다름: access는 store 스코프(store_id/role)를 담는다.
        # exp는 int epoch로 직렬화(JSON에 datetime 못 넣으므로).
        return self._encode(
            {
                "token_type": "access",
                "sub": str(claims.member_id),
                "store_id": str(claims.store_id),
                "store_role": claims.store_role,
                "exp": int(claims.expires_at.timestamp()),
            }
        )

    def issue_refresh_token(self, claims: RefreshTokenClaims) -> str:
        # refresh는 회전/폐기 추적을 위해 jti(token_id)를 담는다(access엔 없음).
        return self._encode(
            {
                "token_type": "refresh",
                "jti": str(claims.token_id),
                "sub": str(claims.member_id),
                "exp": int(claims.expires_at.timestamp()),
            }
        )

    def issue_join_store_token(self, claims: JoinStoreTokenClaims) -> str:
        # 매장 합류 전 임시 토큰이라 store 스코프 없이 member만 식별.
        return self._encode(
            {
                "token_type": "join_store",
                "sub": str(claims.member_id),
                "exp": int(claims.expires_at.timestamp()),
            }
        )

    def verify_access_token(self, token: str) -> AccessTokenClaims:
        # _decode가 서명·만료·token_type을 이미 통과시킴. 여기선 payload → 포트 값객체 복원만.
        payload = self._decode(token, expected_token_type="access")
        try:
            return AccessTokenClaims(
                member_id=UUID(payload["sub"]),
                store_id=UUID(payload["store_id"]),
                store_role=payload["store_role"],
                expires_at=self._expires_at(payload["exp"]),
            )
        # 필드 누락/형식 오류(UUID 파싱 실패 등)는 위조/손상으로 간주해 INVALID로 통일.
        except (KeyError, TypeError, ValueError):
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID) from None

    def verify_refresh_token(self, token: str) -> RefreshTokenClaims:
        payload = self._decode(token, expected_token_type="refresh")
        try:
            return RefreshTokenClaims(
                token_id=UUID(payload["jti"]),
                member_id=UUID(payload["sub"]),
                expires_at=self._expires_at(payload["exp"]),
            )
        except (KeyError, TypeError, ValueError):
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID) from None

    def verify_join_store_token(self, token: str) -> JoinStoreTokenClaims:
        payload = self._decode(token, expected_token_type="join_store")
        try:
            return JoinStoreTokenClaims(
                member_id=UUID(payload["sub"]),
                expires_at=self._expires_at(payload["exp"]),
            )
        except (KeyError, TypeError, ValueError):
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID) from None

    def _encode(self, payload: dict[str, Any]) -> str:
        header = {"alg": self._algorithm, "typ": "JWT"}
        # JWT 규격: base64url(header).base64url(payload)를 서명 입력으로 사용.
        # separators로 공백 없는 canonical JSON을 만들어 인코딩을 안정화.
        signing_input = ".".join(
            [
                self._b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8")),
                self._b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")),
            ]
        )
        signature = hmac.new(
            self._secret_key.encode("utf-8"),
            signing_input.encode("ascii"),
            hashlib.sha256,
        ).digest()
        return f"{signing_input}.{self._b64url_encode(signature)}"

    def _decode(self, token: str, expected_token_type: str) -> dict[str, Any]:
        # 무결성 검증 파이프라인. 어느 단계든 실패하면 동일한 INVALID로 수렴시켜
        # 공격자에게 실패 원인(구조/서명/타입)을 흘리지 않는다.
        try:
            header_segment, payload_segment, signature_segment = token.split(".")
            signing_input = f"{header_segment}.{payload_segment}"
            header = json.loads(self._b64url_decode(header_segment))
            payload = json.loads(self._b64url_decode(payload_segment))
            actual_signature = self._b64url_decode(signature_segment)
        except (ValueError, json.JSONDecodeError):
            # split이 3조각이 아니면 unpack ValueError → 구조 자체가 JWT 아님.
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID) from None

        # alg/typ 고정 확인: "alg":"none" 같은 헤더 스푸핑으로 서명 우회하는 걸 차단.
        if header.get("alg") != self._algorithm or header.get("typ") != "JWT":
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)

        expected_signature = hmac.new(
            self._secret_key.encode("utf-8"),
            signing_input.encode("ascii"),
            hashlib.sha256,
        ).digest()
        # compare_digest: 타이밍 공격 방지용 상수시간 비교(== 쓰면 안 됨).
        if not hmac.compare_digest(actual_signature, expected_signature):
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)

        # 토큰 종류 혼용 방지: refresh를 access 자리에 끼워넣는 걸 막는다.
        if payload.get("token_type") != expected_token_type:
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)

        exp = payload.get("exp")
        # exp 누락/비정수는 위조로 취급(만료 검사를 우회당하지 않도록).
        if not isinstance(exp, int):
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)
        # 만료는 INVALID와 구분: 정상 발급됐으나 시간만 지난 케이스라 EXPIRED로 별도 신호.
        if self._expires_at(exp) <= datetime.now(UTC):
            raise AppException(AuthErrorCode.AUTH_TOKEN_EXPIRED)

        return payload

    @staticmethod
    def _expires_at(exp: int) -> datetime:
        # epoch 초 → tz-aware UTC. now(UTC)와 비교하려면 aware여야 함(naive면 TypeError).
        return datetime.fromtimestamp(exp, tz=UTC)

    @staticmethod
    def _b64url_encode(data: bytes) -> str:
        # JWT는 패딩 없는 base64url을 요구 → 끝의 '=' 제거.
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

    @staticmethod
    def _b64url_decode(data: str) -> bytes:
        # 인코딩 때 제거한 패딩을 4의 배수로 복원(-len % 4개)해야 디코딩 가능.
        padded = data + "=" * (-len(data) % 4)
        try:
            return base64.urlsafe_b64decode(padded.encode("ascii"))
        except ValueError:
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID) from None
