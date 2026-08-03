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


class StoreZoneSnapshotView(BaseModel):
    """TG-193: 에어컨(zone)별 최신 센서 스냅샷. 리딩 없는 에어컨은 latest_* None."""

    aircon_id: str
    aircon_name: str
    latest_temperature_c: Optional[float] = None
    latest_humidity_percent: Optional[float] = None
    latest_sensor_seen_at: Optional[datetime] = None


class RecentEventSourceView(BaseModel):
    """모바일 '최근 이벤트' 피드의 원천 한 행 — 쾌적도 피드백과 자동제어 명령이 같은 모양으로 온다.

    NOTICE 명령의 종류·상태·화자(`command_type`·`command_status`·`command_source`)는 **일부러
    안 싣는다.** 앞의 둘은 조회가 이미 `WHERE` 로 걸러 실어 봐야 상수이고, 화자는 매장에
    안 드러내기로 했다(2026-08-03) — 피드는 명령을 누가 냈든 "자동제어가" 로 쓴다.
    프로덕션 실측으로는 표시 대상 674건 중 639건이 우리 쪽 원격 조작(`MANUAL`)이다.
    화자를 가르기로 하면 이 셋이 아니라 `command_source` 하나만 되살리면 된다.
    """

    source_type: str
    source_id: str
    created_at: datetime
    feedback_type: Optional[str] = None
    payload: dict = Field(default_factory=dict)
    location: Optional[str] = None
