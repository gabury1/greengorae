"""domain · Enum — 소속 상태.

소속 한 건이 살아 있는지를 가르는 닫힌 어휘다. `memberships.status` 컬럼이 담는 값의
정본이고, 저장소·응답 어디서 읽든 이 어휘를 거친다.

- **두 상태를 오간다.** 보관(archive)은 물리 삭제가 아니라 상태 전이이고, 되돌릴 수 있다
  (재활성). 매장 상태(`StoreStatus.ARCHIVED`)가 되돌리지 않는 종착역인 것과 다르다.
- 저장 제약과 짝이다 — `ck_memberships_status` CheckConstraint 가 같은 목록을 들고 있다.
- 값이 소문자다. `StoreStatus` 와 표기가 갈려 있으나 저장된 값이 그러하므로 맞추지 않는다.
"""

from enum import StrEnum


class MembershipStatus(StrEnum):
    ACTIVE = "active"  # 소속이 살아 있다. 세션·권한 판정이 이 상태를 전제한다
    ARCHIVED = "archived"  # 보관됨 — 되돌릴 수 있다(재활성)
