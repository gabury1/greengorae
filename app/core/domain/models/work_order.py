from datetime import date, datetime
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel


class WorkOrderDevice(BaseModel):
    """작업서에 묶인 장치 1개 — 허브 XOR 노드.

    mac_address/name은 배정 시점 스냅샷(장치가 삭제·재배정돼도 이력 유지),
    device_status/node_type은 조회 시 라이브 조인 값(장치가 삭제됐으면 None).
    """

    id: UUID
    hub_id: Optional[UUID] = None
    node_id: Optional[UUID] = None
    device_kind: Literal["HUB", "NODE"]
    mac_address: str
    name: Optional[str] = None
    node_type: Optional[str] = None  # NODE만: SENSOR_NODE | IR_NODE (라이브)
    device_status: Optional[str] = None  # 장치 현재 상태 (라이브, 삭제 시 None)


class WorkOrder(BaseModel):
    id: UUID
    store_id: UUID
    installer_name: str
    installer_phone: Optional[str] = None
    scheduled_date: date
    status: str = "SCHEDULED"
    note: Optional[str] = None
    completed_at: Optional[datetime] = None
    canceled_at: Optional[datetime] = None
    created_at: Optional[datetime] = None


class WorkOrderSummary(WorkOrder):
    store_name: str = ""
    device_count: int = 0


class WorkOrderDetail(WorkOrder):
    store_name: str = ""
    devices: list[WorkOrderDevice] = []


class WorkOrderCloseResult(BaseModel):
    """complete/cancel 트랜잭션 결과 — outcome으로 usecase가 에러를 매핑한다."""

    outcome: Literal["OK", "NOT_FOUND", "ALREADY_CLOSED"]
    work_order: Optional[WorkOrderDetail] = None
    store_status: Optional[str] = None  # complete 후 매장 상태 (cancel은 None)
