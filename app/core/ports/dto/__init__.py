# ports/dto/ — 포트가 반환하는 `@dataclass` DTO 전용 패키지 (§4-2, 06 "모델/DTO 배치 규약").
#
# `ports/models/`가 pydantic 도메인모델(SensorReport 등)을 담는 것과 대응해,
# 여기는 포트 시그니처의 반환 타입으로 쓰이는 얇은 `@dataclass(frozen=True)` DTO를 담는다.
# 이관 배경: auth 포트 파일에 인라인으로 흩어져 있던 DTO를
# ORM 전환(O3/O5)이 매퍼 출력타입으로 소비하기 전에 한 곳으로 모은다(O3-0, move-only).
#
# auth 포트 모듈(`ports/repositories/auth_repository.py`)은 여기서 재수출(re-export)하므로
# 기존 `from app.core.ports.repositories.auth_repository import AuthMember`
# 같은 소비자 임포트는 변경 없이 그대로 동작한다.
# 대시보드 회원·소속 계약(`DashboardMember`·`DashboardMembership` 등)은 여기 없다 —
# `ports/contracts/member.py` 가 소유한다. (2026-08-01 이전에는
# `ports/repositories/admin_repository.py` 가 자기 DTO를 인라인으로 들고 있었고, 그 파일은
# 채널 이름을 단 포트 둘과 함께 걷혔다.)

from app.core.ports.dto.auth import (
    AuthInvitation,
    AuthMember,
    AuthMembership,
    AuthMembershipContext,
    AuthRefreshToken,
    AuthStore,
    MemberStatus,
    MembershipStatus,
    OAuthProvider,
    StoreInvitationIssued,
    StoreInvitationRevoked,
    StoreRole,
    StoreStatus,
)

__all__ = [
    "AuthInvitation",
    "AuthMember",
    "AuthMembership",
    "AuthMembershipContext",
    "AuthRefreshToken",
    "AuthStore",
    "MemberStatus",
    "MembershipStatus",
    "OAuthProvider",
    "StoreInvitationIssued",
    "StoreInvitationRevoked",
    "StoreRole",
    "StoreStatus",
]
