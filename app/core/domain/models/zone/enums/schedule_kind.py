"""domain · Enum — 시간표 전환점 종류."""

from enum import StrEnum


class ScheduleKind(StrEnum):
    SETPOINT = "SETPOINT"  # 그 온도로 켠다
    OFF = "OFF"  # 끈다
    RULE = "RULE"  # 조건이 맡는다(S3). `rule` jsonb 칼럼에 조건이 실린다
    MANUAL = "MANUAL"  # 자동제어를 멈춘다. 그 구간에는 끄기도 온도도 쏘지 않는다
