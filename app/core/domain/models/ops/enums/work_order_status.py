"""domain · Enum — 작업서 상태."""

from enum import StrEnum


class WorkOrderStatus(StrEnum):
    SCHEDULED = "SCHEDULED"  # 작업서를 세운 직후. 닫을 수 있는 유일한 상태다
    COMPLETED = "COMPLETED"  # 설치를 마쳐 닫았다 — 종착
    CANCELED = "CANCELED"  # 설치가 무산돼 닫았다 — 종착
