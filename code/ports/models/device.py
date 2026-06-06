from pydantic import BaseModel
from datetime import datetime, timezone
from typing import Optional


class SensorReport(BaseModel):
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
    timestamp: Optional[datetime] = None

    @classmethod
    def from_mqtt_payload(cls, hub_id: str, data: dict) -> "SensorReport":
        return cls(
            hub_id=hub_id,
            timestamp=datetime.now(timezone.utc),
            **{k: v for k, v in data.items() if k in cls.model_fields and k not in ("hub_id", "timestamp")},
        )


class Command(BaseModel):
    target: str
    type: str
    payload: dict = {}
    cmd_id: int = 0


class CommandEnvelope(BaseModel):
    hub_id: str
    commands: list[Command]
