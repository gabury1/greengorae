"""domain · Enum — 존 생애주기 상태."""

from enum import StrEnum


class ZoneStatus(StrEnum):
    ACTIVE = "ACTIVE"  # 운영 중 — 제어 대상
    INACTIVE = "INACTIVE"  # 접힌 존 — 되돌릴 수 있다
