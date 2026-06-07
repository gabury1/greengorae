from pydantic import BaseModel
from typing import Optional


class SensorReportRecord(BaseModel):
    id: int
    hub_id: str
    node_id: str
    node_type: str
    temperature: Optional[float] = None
    humidity: Optional[float] = None
    lux: Optional[float] = None
    battery_voltage: Optional[float] = None
    ble_rssi: Optional[int] = None
    wifi_rssi: Optional[int] = None
    free_heap: Optional[int] = None
    uptime_ms: Optional[int] = None
    timestamp: str


class CommandLog(BaseModel):
    id: Optional[int] = None
    cmd_id: int
    hub_id: str
    target: str
    type: str
    payload: str = ""
    status: str = "pending"
    created_at: Optional[str] = None
    acked_at: Optional[str] = None
