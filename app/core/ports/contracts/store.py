"""ports · View — 매장 단위 조회 투영 모음(설정·현황 스냅샷·에어컨 스냅샷·최근 이벤트)."""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field

from app.core.domain.models.control.values.temperature_range import TemperatureRange
from app.core.domain.models.store.values.business_hours import BusinessHours
from app.core.domain.models.store.enums.store_status import StoreStatus


class StoreSettingsView(BaseModel):
    temperature_range: Optional[TemperatureRange] = None
    # None = 영업시간 미설정(레거시/신규 store). 빈 weekly로 위장하지 않는다.
    # 저장값은 정본 복원과 같은 값객체로 온다 — 깨진 값은 어댑터가 여기까지 오기 전에 막는다.
    business_hours: Optional[BusinessHours] = None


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
