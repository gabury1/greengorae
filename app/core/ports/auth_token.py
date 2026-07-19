#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Ports · 계약   [폴더: ports]
# 왜 이 레이어인가: 토큰 발급기/검증기의 인터페이스(Protocol)만 '정의'하고 구현은 없다.
#   함께 있는 *TokenClaims 는 토큰에 담길 값객체(프레임워크·I/O 의존 0의 순수 데이터)로,
#   포트 시그니처의 입출력 계약을 이룬다. JWT/PASETO 등 실제 서명·검증 방식은 여기서 모른다 —
#   그건 outbound 어댑터가 이 Protocol 을 구현할 몫. 도메인이 인프라를 모르게 하는 의존성 역전의 축.
# 의존 규칙: ports 는 순수 계약. 도메인/표준라이브러리만 참조, 어댑터·프레임워크(fastapi/jwt lib) import 금지.
# 경계 점검: ✅ import 는 stdlib(dataclasses/datetime/typing/uuid)와 같은 ports 레이어의
#   auth_repository.StoreRole 뿐 — 구체 인프라나 프레임워크 참조 없음. 계약 순수성 유지.
#═══════════════════════════════════════════════════════
"""인증 토큰 포트 — 토큰 발급/검증의 도메인측 계약.

목적: 액세스/리프레시/가입(join-store) 토큰의 발급기(TokenIssuer)와
검증기(TokenVerifier) 인터페이스를 정의한다. 애플리케이션 유스케이스는 이 Protocol 에만
의존하고, 실제 서명 라이브러리는 outbound 어댑터가 구현해 주입한다.

핵심 책임:
- 각 토큰이 실어 나를 클레임을 불변 값객체(frozen dataclass)로 고정.
- 발급/검증 두 방향의 계약을 Protocol 로 분리(발급만 필요한 곳/검증만 필요한 곳을 좁게 의존).

주요 협력자: 같은 ports 레이어의 StoreRole(AccessTokenClaims 의 권한 필드).
이 계약의 구현체는 outbound 어댑터, 소비자는 인증 관련 application 유스케이스.
"""
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable
from uuid import UUID

from app.core.ports.auth_repository import StoreRole


@dataclass(frozen=True)
class AccessTokenClaims:
    # 액세스 토큰: 매 요청 인가에 필요한 최소 신원+권한(store_role)까지 담아
    # 검증 시 DB 재조회 없이 권한 판정이 가능하게 한다.
    member_id: UUID
    store_id: UUID
    store_role: StoreRole
    expires_at: datetime


@dataclass(frozen=True)
class RefreshTokenClaims:
    # 리프레시 토큰: token_id 로 서버측 회전/폐기 추적이 가능하도록 식별자를 별도로 실는다.
    token_id: UUID
    member_id: UUID
    expires_at: datetime


@dataclass(frozen=True)
class JoinStoreTokenClaims:
    # 매장 가입 초대용 단기 토큰: 아직 매장 소속이 없으므로 member_id만 담는다(store 정보 없음).
    member_id: UUID
    expires_at: datetime


@runtime_checkable
class TokenIssuer(Protocol):
    # 발급 전용 포트 — 검증과 분리해, 발급만 하는 곳이 verify 의존을 지지 않게 한다.
    def issue_access_token(self, claims: AccessTokenClaims) -> str: ...

    def issue_refresh_token(self, claims: RefreshTokenClaims) -> str: ...

    def issue_join_store_token(self, claims: JoinStoreTokenClaims) -> str: ...


@runtime_checkable
class TokenVerifier(Protocol):
    # 검증 전용 포트 — 문자열 토큰을 다시 클레임 값객체로 복원(위조/만료 판정은 구현체 책임).
    def verify_access_token(self, token: str) -> AccessTokenClaims: ...

    def verify_refresh_token(self, token: str) -> RefreshTokenClaims: ...

    def verify_join_store_token(self, token: str) -> JoinStoreTokenClaims: ...
