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


class RecentEventDetailRowView(BaseModel):
    """상세 한 줄 — 화면이 그대로 찍는다."""

    label: str
    value: str


class RecentEventView(BaseModel):
    """피드 한 항목. **이 모양이 그대로 wire 로 나간다**(라우터가 `success()` 로 직행시킨다).

    ⚠️ **필드 순서가 계약이다.** 응답 JSON 의 키 순서가 이 선언 순서다 — 바꾸면 바이트가
    달라진다(wire 스냅샷이 그것을 잰다).

    앱이 파싱하는 것과 그냥 뿌리는 것이 섞여 있다(2026-08-03 앱 레포 실측):
      · 파싱  `event_type` · `status` — enum 으로 받고 모르는 값은 `unknown` 폴백
      · 표시  `action` · `title` · `body` · `detail_rows` — 한국어 문자열을 그대로 찍는다
    그래서 앞의 둘은 값을 함부로 못 바꾸고, 뒤의 것들은 문구를 고쳐도 앱이 안 깨진다.
    """

    id: str
    event_type: str
    created_at: str
    location: Optional[str] = None
    action: str
    status: str
    title: str
    body: str
    detail_rows: list[RecentEventDetailRowView] = Field(default_factory=list)


class RecentEventsPageView(BaseModel):
    """피드 한 페이지. `next_cursor` 가 `None` 이면 마지막이다.

    ⚠️ 전 판본은 유즈케이스가 **생 dict** 를 뱉었다. 그러면 `next_cursor` 키를 빠뜨리거나
    오타를 내도 조용히 통과한다 — 라우터가 `success()` 로 직행시켜서 `RecentEventsResponse`
    DTO 가 런타임에 안 돌기 때문이다(그 DTO 는 문서 역할만 한다). 반환을 타입으로 세우면
    그 자리를 pydantic 이 잡는다.
    """

    items: list[RecentEventView] = Field(default_factory=list)
    next_cursor: Optional[str] = None


class RecentEventSourceView(BaseModel):
    source_type: str
    source_id: str
    created_at: datetime
    feedback_type: Optional[str] = None
    command_type: Optional[str] = None
    command_status: Optional[str] = None
    command_source: Optional[str] = None
    payload: dict = Field(default_factory=dict)
    location: Optional[str] = None
