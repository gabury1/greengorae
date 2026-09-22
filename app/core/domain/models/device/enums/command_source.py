"""domain · Enum — 명령 출처."""

from enum import StrEnum


class CommandSource(StrEnum):
    AUTO = "AUTO"  # 자동제어 판단에서 나왔다
    MANUAL = "MANUAL"  # 사람이 지시했다 — member_id 가 반드시 있다
    SYSTEM = "SYSTEM"  # 시스템 내부 동작(점검·복구 등)
