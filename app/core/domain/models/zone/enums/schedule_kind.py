"""domain · Enum — 시간표 전환점 종류."""

from enum import StrEnum


class ScheduleKind(StrEnum):
    SETPOINT = "SETPOINT"  # 그 온도로 켠다
    OFF = "OFF"  # 끈다
    RULE = "RULE"  # 조건이 맡는다(S3). `rule` jsonb 칼럼에 조건이 실린다
