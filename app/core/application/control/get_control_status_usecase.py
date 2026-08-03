"""application · Usecase — 대시보드 제어 화면이 읽는 현재 제어 상태.

매장의 존(에어컨)별 현재 온도를 모아 한 화면 몫으로 낸다. 조회는 최신 측정을 그대로
실어 오고, **그중 무엇이 아직 '현재'인지를 여기서 정한다** — 그 임계가 업무 판단이라
저장소가 쥘 것이 아니기 때문이다.

- 조회 포트에서 존별 최신 온도를 받아, 묵은 것을 걸러 응답으로 세운다.
- 맡길 도메인 서비스가 없다. 신선도 판정은 `SensorReading` 이 쥔 규칙을 부르는 것뿐이다.
- 트랜잭션을 열지 않는다. 조회뿐이다.
- NOTICE `phase` 는 상수다. probe·자동제어가 철거돼(2026-07-27) 다른 값이 존재하지 않는데,
  wire 계약이라 필드는 남겨 둔다 — 앱·대시보드가 이 키를 보고 있을 수 있다.
"""

from datetime import datetime
from typing import Callable

from pydantic import BaseModel, Field

from app.common.clock import utc_now
from app.core.domain.models.telemetry.sensor_reading import SensorReading
from app.core.ports.queries.control_zone_queries import ControlZoneQueries

# 제어가 돌고 있다는 뜻. probe·자동제어 철거 후 남은 유일한 값이다.
CONTROLLING = "controlling"


class ZoneSummaryResult(BaseModel):
    """존 하나의 최신 온도. `ControlStatusResult` 가 품는다.

    NOTICE **묵은 값도 실린다.** 존을 빼는 대신 `stale` 로 표시하는 이유는, 목록에서
    사라지면 화면이 "에어컨이 없다"로 읽기 때문이다 — 실제로는 있고 센서만 죽은 것이다.
    """

    name: str  # 에어컨 이름("1층 홀"). 매장이 붙인 말이라 형식이 없다
    temp: float  # 섭씨. **`stale` 이 참이면 이 값을 현재 온도로 쓰면 안 된다**
    # 서버 판정. 임계는 `SensorReading.STALE_AFTER` 이고 그 정본은 도메인에 있다 —
    # 화면이 자기 임계로 다시 판정하면 같은 값이 화면마다 다르게 보인다.
    stale: bool = False
    # 잰 시각(ISO 8601). `stale` 만으로는 "얼마나" 오래됐는지 못 그리므로 함께 싣는다.
    measured_at: str


class ControlStatusResult(BaseModel):
    """`GetControlStatusUsecase.execute` 의 반환 — 제어 화면 한 벌."""

    phase: str  # 지금은 언제나 "controlling"
    # 센서 리딩이 아예 없는 존은 빠진다(조회 계약). 묵은 존은 `stale` 로 표시해 남긴다.
    zones: list[ZoneSummaryResult] = Field(default_factory=list)


class GetControlStatusUsecase:
    def __init__(
        self,
        zone_queries: ControlZoneQueries,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.zone_queries = zone_queries
        # 신선도는 "지금"과의 거리라 시계가 필요하다. 주입받는 이유는 그것이 비결정적이기
        # 때문이고, 테스트가 묵은 값을 재현하려면 이 손잡이가 있어야 한다.
        self.clock = clock

    def execute(self, store_id: str) -> ControlStatusResult:
        """제어 화면 한 벌을 만든다.

        1. 조회 포트에서 존별 최신 온도를 받는다. 묵은 값도 섞여 온다.
        2. 존마다 `SensorReading.STALE_AFTER` 를 넘겼는지 판정해 표시한다.
        3. 판정 결과를 붙여 존 목록으로 세운다.

        Args:
            store_id: 매장 식별자. uuid 가 아니거나 없는 매장이면 존 목록이 빈다.
        Returns:
            `phase` 는 상수이고, `zones` 는 리딩이 있는 존을 **묵었든 아니든 전부** 담는다.
            묵은 것은 `stale=True` 로 표시된다 — 표시 없이 내보내면 며칠 전 온도가
            '현재 온도'로 화면에 걸린다(2026-08-03 실측: 25일 묵은 값이 그렇게 나가고 있었다).
        """
        now = self.clock()
        zones = [
            ZoneSummaryResult(
                name=zone.aircon_name,
                temp=zone.temperature_c,
                stale=SensorReading.judge_stale(zone.measured_at, now),
                measured_at=zone.measured_at.isoformat(),
            )
            for zone in self.zone_queries.get_store_zone_temperatures(store_id)
        ]
        return ControlStatusResult(phase=CONTROLLING, zones=zones)
