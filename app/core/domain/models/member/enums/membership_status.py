"""domain · Enum — 소속 상태."""

from enum import StrEnum


class MembershipStatus(StrEnum):
    ACTIVE = "active"  # 소속이 살아 있다. 세션·권한 판정이 이 상태를 전제한다
    ARCHIVED = "archived"  # 보관됨 — 되돌릴 수 있다(재활성)
