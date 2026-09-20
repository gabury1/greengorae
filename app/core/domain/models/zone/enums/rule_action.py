"""domain · Enum — 규칙 조건이 걸렸을 때 서버가 하는 일."""

from enum import StrEnum


class RuleAction(StrEnum):
    SETPOINT = "SETPOINT"  # 그 온도로 켠다
    OFF = "OFF"  # 끈다
