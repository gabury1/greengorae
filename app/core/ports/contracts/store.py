"""ports · View — 매장 단위 조회 투영 모음(설정·현황 스냅샷·존 스냅샷·최근 이벤트).

매장 리포지토리 포트가 돌려주는 조회 결과의 형태를 규정한다. 매장 설정, 정책·최신
센서·절감 지표를 조인한 현황 한 줄, 에어컨(zone)별 최신 센서, 피드백·명령을 한 형태로
합친 최근 이벤트 원천이 여기 산다. 조인 결과를 담기만 하고 도메인 불변식은 강제하지
않는다(validator 0).

- 미설정과 결측을 값으로 구분한다. 특히 business_hours의 None은 "영업시간 미설정"이며
  빈 weekly dict로 위장하지 않는다.
- RecentEventSourceView는 서로 다른 원천(피드백/명령)을 한 행 모양으로 합친 통합
  투영이라, source_type에 따라 채워지는 필드가 달라진다.
- 시각은 datetime 그대로 담는다(문자열 직렬화는 바깥에서).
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
