from pydantic import BaseModel
from datetime import datetime
from decimal import Decimal
from typing import Optional
from uuid import UUID


class Aircon(BaseModel):
    id: UUID
    store_id: UUID
    name: str
    brand: str
    protocol: str
    model: Optional[str] = None
    rated_kw: Optional[Decimal] = None
    install_location: Optional[str] = None
    status: str = "ACTIVE"
    created_at: datetime
    updated_at: datetime


class Hub(BaseModel):
    id: UUID
    store_id: Optional[UUID] = None
    name: str
    mac_address: str
    firmware_version: Optional[str] = None
    ip_address: Optional[str] = None
    status: str = "PROVISIONING"
    node_count: int = 0  # 소속 노드 수 — 목록 조회 시 채워진다 (BE6)
    last_seen_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class Node(BaseModel):
    id: UUID
    aircon_id: Optional[UUID] = None
    hub_id: UUID
    name: Optional[str] = None
    mac_address: str
    node_type: str
    firmware_version: str
    install_location: Optional[str] = None
    install_note: Optional[str] = None
    setpoint_offset: float = 0.0  # TG-159: 존(센서)별 목표온도 오프셋(℃). base setpoint에 가산. 기본 0=무회귀
    status: str = "PROVISIONING"
    last_seen_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
