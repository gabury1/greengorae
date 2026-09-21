"""ports · Contract — access/refresh/join-store 토큰이 담는 클레임 계약."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.core.domain.models.member.enums.store_role import StoreRole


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
