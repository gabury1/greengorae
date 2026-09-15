"""ports · View — 매장 단위 조회 투영 모음(설정·현황 스냅샷·에어컨 스냅샷·최근 이벤트).

매장 리포지토리 포트가 돌려주는 조회 결과의 형태를 규정한다. 매장 설정, 정책·최신
센서·절감 지표를 조인한 현황 한 줄, 에어컨별 최신 센서, 피드백·명령을 한 형태로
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
from app.core.domain.models.store.enums.store_status import StoreStatus


class BusinessDayHoursView(BaseModel):
    """한 요일의 영업시간. 쉬는 요일이면 이 자리가 통째로 None 이다."""

    open: Optional[str] = None  # "HH:MM". 저장값이 깨졌으면 없다.
    close: Optional[str] = None  # "HH:MM". 없는 조건은 open 과 같다.


class WeeklyBusinessHoursView(BaseModel):
    """요일별 영업시간. 키가 빠진 저장값도 받아야 해서 일곱 다 기본값 None 이다."""

    mon: Optional[BusinessDayHoursView] = None
    tue: Optional[BusinessDayHoursView] = None
    wed: Optional[BusinessDayHoursView] = None
    thu: Optional[BusinessDayHoursView] = None
    fri: Optional[BusinessDayHoursView] = None
    sat: Optional[BusinessDayHoursView] = None
    sun: Optional[BusinessDayHoursView] = None


class BusinessHoursOverrideView(BaseModel):
    """특정 날짜 예외(임시휴무·시간변경). `closed=True` 면 open/close 는 뜻이 없다."""

    date: str  # "YYYY-MM-DD". 이 필드가 없는 항목은 어댑터가 버린다(식별이 안 된다).
    closed: Optional[bool] = None
    reason: Optional[str] = None
    open: Optional[str] = None  # "HH:MM".
    close: Optional[str] = None  # "HH:MM".


class BusinessHoursView(BaseModel):
    """`stores.business_hours` JSONB 투영.

    NOTE **검증기를 두지 않고 전 필드에 기본값을 둔다.** 이 컬럼은 스키마 없는 JSONB 라
    `{}`·`weekly: null`·키가 빠진 요일 같은 모양이 저장돼 있을 수 있다. 규칙을 조이면
    그 옛 값을 읽는 순간 조회가 통째로 터진다 — 전에 실제로 그랬다(`{}` 를 넣으면
    `GET /mobile/settings` 가 500 이었고, 방어라고 적힌 상수는 반대편 쓰기 경로에
    도달 불가인 채 있었다). 관용 파싱은 어댑터(`postgres_store_queries.get_settings`)가
    진다. 옆 갈래인 `stores.schedule` 도 같은 규율이다(관용 조회 / 엄격 쓰기).
    """

    # `weekly` 는 Optional 이다 — 저장값에 `"weekly": null` 이 실재할 수 있어서다.
    # 기본값 팩토리로 두면 그 모양을 **거부**한다(pydantic 은 명시적 None 을 기본값으로
    # 대체하지 않는다). 요일 일곱을 채우는 정규화는 밖으로 나갈 때
    # (`BusinessHoursResult.of`) 하고, 투영은 저장된 대로만 받는다.
    weekly: Optional[WeeklyBusinessHoursView] = None
    overrides: list[BusinessHoursOverrideView] = Field(default_factory=list)


class StoreSettingsView(BaseModel):
    temperature_range: Optional[TemperatureRange] = None
    # None = 영업시간 미설정(레거시/신규 store). 빈 weekly로 위장하지 않는다.
    business_hours: Optional[BusinessHoursView] = None


class StoreStatusSnapshotView(BaseModel):
    store_id: str
    store_name: str
    # 어휘로 든다 — DB 가 `ck_stores_status` CHECK 로 이 넷을 강제하므로 저장된 옛 값이
    # 어휘 밖일 수 없다(`View.md` §7 이 경계하는 상황이 성립하지 않는다). 읽기 모델
    # `SessionStoreView.status` 가 이미 같은 모양이다.
    store_status: StoreStatus
    active_policy_exists: bool
    policy_min_c: Optional[float] = None
    policy_max_c: Optional[float] = None
    latest_temperature_c: Optional[float] = None
    latest_humidity_percent: Optional[float] = None
    latest_sensor_seen_at: Optional[datetime] = None
    last_applied_at: Optional[datetime] = None
    ac_count: int = 0


class StoreAirconSnapshotView(BaseModel):
    """TG-193: 에어컨별 최신 센서 스냅샷. 리딩 없는 에어컨은 latest_* None."""

    aircon_id: str
    aircon_name: str
    # 그 에어컨이 걸린 구역. 배정 전에도 에어컨은 존재하므로(`aircons.zone_id` 는 nullable)
    # 미배정이면 None 이다 — 결측이 아니라 "아직 어느 구역에도 안 걸렸다"는 값이다.
    # 이 투영이 구역을 싣는 것은 구역 대표 온도(`ListZonesUsecase`)가 에어컨 리딩을
    # 구역으로 묶기 때문이고, 그래서 구역마다 따로 묻는 조회가 생기지 않는다.
    zone_id: Optional[str] = None
    latest_temperature_c: Optional[float] = None
    latest_humidity_percent: Optional[float] = None
    latest_sensor_seen_at: Optional[datetime] = None


class RecentEventSourceView(BaseModel):
    """모바일 '최근 이벤트' 피드의 원천 한 행 — 쾌적도 피드백과 자동제어 명령이 같은 모양으로 온다.

    NOTE 명령의 종류·상태·화자(`command_type`·`command_status`·`command_source`)는 **일부러
    안 싣는다.** 앞의 둘은 조회가 이미 `WHERE` 로 걸러 실어 봐야 상수이고, 화자는 매장에
    안 드러내기로 했다 — 피드는 명령을 누가 냈든 "자동제어가" 로 쓴다.
    프로덕션 실측으로는 표시 대상 674건 중 639건이 우리 쪽 원격 조작(`MANUAL`)이다.
    화자를 가르기로 하면 이 셋이 아니라 `command_source` 하나만 되살리면 된다.
    """

    source_type: str
    source_id: str
    created_at: datetime
    feedback_type: Optional[str] = None
    payload: dict = Field(default_factory=dict)
    location: Optional[str] = None
