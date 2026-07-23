"""매장(store) 도메인 read model — 매장 현황/설정/최근이벤트 조회용 값 객체 모음."""

import math
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field, model_validator

# 냉방기가 물리적으로 안전하게 낼 수 있는 목표 온도 범위. manual_control의 0~40과는
# 별개 개념(자동제어 목표 범위 vs 수동 즉시명령 범위) — 여기서 합치지 않는다.
MIN_SAFE_TARGET_TEMP_C = 16.0
MAX_SAFE_TARGET_TEMP_C = 30.0


class TemperatureRange(BaseModel):
    min_c: float
    max_c: float

    @model_validator(mode="after")
    def validate_range(self) -> "TemperatureRange":
        if not math.isfinite(self.min_c) or not math.isfinite(self.max_c):
            raise ValueError("min_c/max_c는 유한한 값이어야 합니다")
        if self.min_c > self.max_c:
            raise ValueError(f"min_c({self.min_c}) > max_c({self.max_c}): 역전 금지")
        if self.min_c < MIN_SAFE_TARGET_TEMP_C or self.max_c > MAX_SAFE_TARGET_TEMP_C:
            raise ValueError(
                f"허용 범위 {MIN_SAFE_TARGET_TEMP_C}~{MAX_SAFE_TARGET_TEMP_C}"
                f"℃를 벗어남: min_c={self.min_c}, max_c={self.max_c}"
            )
        return self


class StoreSettings(BaseModel):
    temperature_range: Optional[TemperatureRange] = None
    # None = 영업시간 미설정(레거시/신규 store). 빈 weekly로 위장하지 않는다.
    business_hours: Optional[dict] = None


class StoreStatusSnapshot(BaseModel):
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


class StoreZoneSnapshot(BaseModel):
    """TG-193: 에어컨(zone)별 최신 센서 스냅샷. 리딩 없는 에어컨은 latest_* None."""

    aircon_id: str
    aircon_name: str
    latest_temperature_c: Optional[float] = None
    latest_humidity_percent: Optional[float] = None
    latest_sensor_seen_at: Optional[datetime] = None


class RecentEventSource(BaseModel):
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
