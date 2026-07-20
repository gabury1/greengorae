#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Model   [폴더: domain/models]
# 왜 이 레이어인가: 인증 토큰이 실어 나르는 클레임(access/refresh/join-store)의 순수 값객체.
#   토큰 서명 방식(JWT/PASETO)이 뭐든 안 바뀌는 "토큰에 담기는 사실"의 핵이라 도메인이다.
#   도메인 서비스(auth_policy)가 access 클레임과 현재 컨텍스트의 일치를 판정하므로 여기 둔다.
#   (구 위치: ports/auth_token.py — 데이터를 도메인으로 승격. 포트엔 발급/검증 Protocol 만 남긴다.)
# 의존 규칙: 도메인은 밖으로 import하지 않는다. 표준 라이브러리 + 같은 도메인의 auth(StoreRole)만.
# 경계 점검: ✅ 순수 frozen dataclass. import는 stdlib와 domain.models.auth(StoreRole)뿐 — 인프라 0.
#═══════════════════════════════════════════════════════
"""인증 토큰 클레임 도메인 값객체.

목적: access/refresh/join-store 토큰이 담을 불변 클레임을 고정한다.
핵심 책임:
  - AccessTokenClaims: 매 요청 인가용 최소 신원+권한(store_role)까지 담아 DB 재조회 없이 판정 가능.
  - RefreshTokenClaims: token_id 로 서버측 회전/폐기 추적.
  - JoinStoreTokenClaims: 매장 소속 전 단계의 단기 가입 토큰(member_id 만).
주요 협력자: ports.auth_token(이 값들을 입출력으로 쓰는 TokenIssuer/TokenVerifier 계약),
  domain.services.auth_policy(access 클레임↔컨텍스트 일치 판정).
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.core.domain.models.auth import StoreRole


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
