"""domain · Enum — 존 운영 모드."""

from enum import StrEnum


class OperationMode(StrEnum):
    AUTO = "AUTO"  # 자동 운영 — 시간표대로 돈다. 아무 지시가 없을 때의 답이기도 하다
    MANUAL = "MANUAL"  # 사장님이 잡고 있다 — 이 구간에는 아무것도 안 쏜다
