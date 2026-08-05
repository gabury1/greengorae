# ports/dto/ — 포트가 반환하는 `@dataclass` DTO 전용 패키지 (§4-2, 06 "모델/DTO 배치 규약").
#
# `ports/models/`가 pydantic 도메인모델(SensorReport 등)을 담는 것과 대응해,
# 여기는 포트 시그니처의 반환 타입으로 쓰이는 얇은 `@dataclass(frozen=True)` DTO를 담는다.
# 이관 배경: auth 포트 파일에 인라인으로 흩어져 있던 DTO를
# ORM 전환(O3/O5)이 매퍼 출력타입으로 소비하기 전에 한 곳으로 모은다(O3-0, move-only).
#
# 2026-08-05: 그 이관이 남긴 재수출을 걷었다. 소비자가 0인데도 `refresh_token_repository`
# 가 이 네 어휘를 다시 내보내고 있었고, 그 우회 경로에 다른 타입들이 편승했다 —
# 저장소 포트에서 계약 타입을 꺼내는 import 가 셋 생겼다. 이제 전부 정본에서 가져간다.
# 대시보드 회원·소속 계약(`DashboardMember`·`MembershipView` 등)은 여기 없다 —
# `ports/contracts/member.py` 가 소유한다. (2026-08-01 이전에는
# `ports/repositories/admin_repository.py` 가 자기 DTO를 인라인으로 들고 있었고, 그 파일은
# 채널 이름을 단 포트 둘과 함께 걷혔다.)

from app.core.ports.dto.auth import MemberStatus, MembershipStatus, OauthProvider, StoreRole, StoreStatus
from app.core.ports.contracts.session import SessionContextView, SessionMemberView, SessionStoreView


__all__ = [
    "SessionMemberView",
    "SessionContextView",
    "SessionStoreView",
    "MemberStatus",
    "MembershipStatus",
    "OauthProvider",
    "StoreRole",
    "StoreStatus",
]
