from pydantic import BaseModel
from datetime import datetime
from decimal import Decimal
from typing import Optional
from uuid import UUID


class SensorReading(BaseModel):
    id: UUID
    node_id: UUID
    temperature: Decimal
    humidity: Optional[Decimal] = None
    extra: Optional[dict] = None
    measured_at: datetime
    created_at: datetime


class DeviceStatusLog(BaseModel):
    id: UUID
    device_type: str
    device_id: UUID
    battery_level: Optional[int] = None
    rssi: int
    uptime_seconds: int
    free_heap: Optional[int] = None
    is_online: bool
    recorded_at: datetime
    created_at: datetime


class WeatherReading(BaseModel):
    id: UUID
    region: str
    temperature: Decimal
    humidity: Optional[Decimal] = None
    extra: Optional[dict] = None
    source: str
    measured_at: datetime
    created_at: datetime
