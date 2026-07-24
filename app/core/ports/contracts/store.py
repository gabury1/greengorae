"""매장(store) 조회 결과 read model 모음.

핵심 책임:
- StoreSettingsView: 매장 설정(목표 온도 범위·영업시간) 조회 투영. 둘 다 미설정 가능 → Optional.
- StoreStatusSnapshotView: 매장 현황 한 줄 요약(정책·최신 센서·절감 지표 조인 결과).
- StoreZoneSnapshotView: 에어컨(zone)별 최신 센서 스냅샷.
- RecentEventSourceView: 최근 이벤트 원천(피드백·명령)을 한 형태로 통합한 투영.
주요 협력자: domain.models.control의 TemperatureRange 값객체. 포트가 조회 결과를 담아 반환하는 read model(도메인 불변식 없음 — validator 0).
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field

from app.core.domain.models.control.values.temperature_range import TemperatureRange


class StoreSettingsView(BaseModel):
    temperature_range: Optional[TemperatureRange] = None
    # None = 영업시간 미설정(레거시/신규 store). 빈 weekly로 위장하지 않는다.
    business_hours: Optional[dict] = None


class StoreStatusSnapshotView(BaseModel):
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


class StoreZoneSnapshotView(BaseModel):
    """TG-193: 에어컨(zone)별 최신 센서 스냅샷. 리딩 없는 에어컨은 latest_* None."""

    aircon_id: str
    aircon_name: str
    latest_temperature_c: Optional[float] = None
    latest_humidity_percent: Optional[float] = None
    latest_sensor_seen_at: Optional[datetime] = None


class RecentEventSourceView(BaseModel):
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
