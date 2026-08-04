"""auth 도메인 배럴.

NOTICE **세션 판정 입력(`SessionContextView` 등)은 여기 없다.** 어댑터가 만들어 위로 건네는
View 라 `ports/contracts/session.py` 에 산다 — 도메인 배럴이 그것을 재수출하면 도메인이 포트를
참조하게 되어 방향이 뒤집힌다(2026-08-05).
"""

from app.core.domain.models.auth.refresh_token import RefreshToken
from app.core.domain.models.auth.values.session import MobileSession

# 닫힌 어휘는 auth 가 소유하지 않는다 — member·store 도메인의 정본 enum 에서 그대로 재수출한다.
from app.core.domain.models.member.enums.membership_status import MembershipStatus
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.member import MemberStatus, OauthProvider
from app.core.domain.models.store.enums.store_status import StoreStatus

__all__ = [
    "MobileSession",
    "RefreshToken",
    "MemberStatus",
    "MembershipStatus",
    "OauthProvider",
    "StoreRole",
    "StoreStatus",
]
