"""시간표 전환점에 **무슨 일이** 일어났나를 가르는 어휘."""

from enum import StrEnum


class ScheduleChangeKind(StrEnum):
    CREATED = "CREATED"  # 없던 좌표에 전환점이 새로 섰다
    UPDATED = "UPDATED"  # 좌표는 그대로고 값이 바뀌었다 — 끄기로 바꾼 것도 여기다
    MOVED = "MOVED"  # 전환점이 다른 좌표로 옮겨졌다. 값도 함께 바뀌었을 수 있다
    DELETED = "DELETED"  # 전환점 자체가 사라졌다 — 앞선 값이 그 구간을 이어 간다
