"""domain · Enum — 시간표 전환점 종류."""

from enum import StrEnum


class ScheduleKind(StrEnum):
    SETPOINT = "SETPOINT"  # 그 온도로 켠다
    OFF = "OFF"  # 끈다
    # NOTE 다음 판(S3)에서 `RULE` 이 여기 추가된다 — 조건이 맡는다. `rule` jsonb 칼럼과
    # `ck_zone_schedules_kind_value` 갱신이 함께 온다.
