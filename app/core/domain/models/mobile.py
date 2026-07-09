from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class MobileTemperatureRange(BaseModel):
    min_c: float
    max_c: float


class MobileSettings(BaseModel):
    temperature_range: Optional[MobileTemperatureRange] = None
    # None = 영업시간 미설정(레거시/신규 store). 빈 weekly로 위장하지 않는다.
    business_hours: Optional[dict] = None


class MobileHomeSnapshot(BaseModel):
    store_id: str
    store_name: str
    store_status: str
    active_policy_exists: bool
    policy_min_c: Optional[float] = None
    policy_max_c: Optional[float] = None
    latest_temperature_c: Optional[float] = None
    latest_humidity_percent: Optional[float] = None
    latest_sensor_seen_at: Optional[datetime] = None
    pause_reflected_at: Optional[datetime] = None
    last_applied_at: Optional[datetime] = None
    ac_count: int = 0
    rated_power_kw: Optional[float] = None
    avoided_runtime_min: Optional[int] = None


class MobileHomeZoneSnapshot(BaseModel):
    """TG-193: 에어컨(zone)별 최신 센서 스냅샷. 리딩 없는 에어컨은 latest_* None."""

    aircon_id: str
    aircon_name: str
    latest_temperature_c: Optional[float] = None
    latest_humidity_percent: Optional[float] = None
    latest_sensor_seen_at: Optional[datetime] = None


class MobileRecentEventSource(BaseModel):
    source_type: str
    source_id: str
    created_at: datetime
    feedback_type: Optional[str] = None
    command_type: Optional[str] = None
    command_status: Optional[str] = None
    command_source: Optional[str] = None
    decision_id: Optional[str] = None
    payload: dict = Field(default_factory=dict)
    location: Optional[str] = None
