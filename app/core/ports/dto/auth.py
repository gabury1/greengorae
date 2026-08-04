# 세션 판정 입력(`SessionContextView` 등)은 여기서 재수출하지 않는다 — 2026-08-05 에
# `ports/contracts/session.py` 로 갔고, 쓰는 쪽이 그 자리를 직접 가리킨다.

# 닫힌 어휘(역할·상태)는 DTO 가 아니라 도메인 enum 이다. 정본에서 그대로 재수출한다.
from app.core.domain.models.member.enums.membership_status import (
    MembershipStatus as MembershipStatus,
)
from app.core.domain.models.member.enums.store_role import StoreRole as StoreRole
from app.core.domain.models.member.member import (
    MemberStatus as MemberStatus,
    OauthProvider as OauthProvider,
)
from app.core.domain.models.store.enums.store_status import StoreStatus as StoreStatus
