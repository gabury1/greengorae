"""`GetControlStatusUsecase` — 무엇이 아직 '현재 온도'인가.

NOTE 2026-08-03 실측: 신선도 판정이 아예 없어서 **25일 묵은 값이 '현재 온도'로 나가고
있었다**(`test` 매장 두 존, 603.7시간). 같은 순간 모바일 홈은 같은 센서를 두고 `--` 를
띄운다 — 두 화면이 다른 말을 하고 있었다.

**묵은 존을 빼지 않고 `stale` 로 표시한다.** 목록에서 사라지면 화면이 "에어컨이 없다"로
읽는데, 실제로는 에어컨이 있고 센서만 죽은 것이다.

임계의 정본은 `SensorReading.STALE_AFTER`(10분)다. 여기서 그 값을 숫자로 다시 적지 않는
이유는 적으면 두 벌이 되기 때문이고, 그래서 **임계를 기준으로 상대 시각을 만든다.**
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.core.application.control.get_control_status_usecase import (
    CONTROLLING,
    ControlStatusResult,
    GetControlStatusUsecase,
)
from app.core.domain.models.telemetry.sensor_reading import SensorReading
from app.core.ports.contracts.control import ZoneTemperatureView

NOW = datetime(2026, 6, 7, 12, 0, tzinfo=timezone.utc)
STALE_AFTER = SensorReading.STALE_AFTER


class FakeControlZoneQueries:
    """조회 포트 대역 — **묵은 값도 그대로 준다.**

    실제 조회가 그렇기 때문이다. 여기서 걸러 주면 "신선도는 응용층 몫"이라는 계약이
    초록 뒤에 숨어, 유즈케이스가 판정을 안 해도 통과한다.
    """

    def __init__(self, zones: list[ZoneTemperatureView] | None = None) -> None:
        self._zones = zones or []
        self.calls: list[str] = []

    def get_store_zone_temperatures(self, store_id: str) -> list[ZoneTemperatureView]:
        self.calls.append(store_id)
        return self._zones


def zone(name: str, temp: float, *, age: timedelta = timedelta(0)) -> ZoneTemperatureView:
    return ZoneTemperatureView(aircon_name=name, temperature_c=temp, measured_at=NOW - age)


def usecase(*zones: ZoneTemperatureView) -> GetControlStatusUsecase:
    return GetControlStatusUsecase(FakeControlZoneQueries(list(zones)), clock=lambda: NOW)


def test_fresh_zone_is_reported_with_its_temperature():
    result = usecase(zone("1층 홀", 24.0)).execute("store-1")

    assert result.phase == CONTROLLING
    assert [(z.name, z.temp) for z in result.zones] == [("1층 홀", 24.0)]


@pytest.mark.parametrize(
    ("age", "왜"),
    [
        (STALE_AFTER, "임계 정각 — judge_stale 이 >= 다"),
        (timedelta(days=25), "실제로 프로덕션에 있던 값"),
    ],
)
def test_stale_zone_is_kept_but_flagged(age, 왜):
    """묵은 존은 **남되 표시된다** — 사라지면 에어컨이 없는 것처럼 보인다. {왜}"""
    result = usecase(zone("1층 홀", 24.0, age=age)).execute("store-1")

    assert len(result.zones) == 1
    assert result.zones[0].stale is True


def test_the_threshold_itself_is_already_stale():
    """임계 **정각이 이미 묵은 것**이다 — `judge_stale` 이 `>=` 로 판정한다.

    경계를 반대로 잡으면 같은 값이 제어 화면과 모바일 홈에서 다르게 보인다. 그 판정의
    정본은 엔티티이므로 여기서 다시 정하지 않고 따라간다.
    """
    at_threshold = usecase(zone("1층 홀", 24.0, age=STALE_AFTER)).execute("store-1")
    just_inside = usecase(zone("1층 홀", 24.0, age=STALE_AFTER - timedelta(seconds=1))).execute("s")

    assert at_threshold.zones[0].stale is True
    assert just_inside.zones[0].stale is False


def test_each_zone_is_judged_on_its_own():
    """존마다 따로 판정한다 — 하나가 묵었다고 옆 존까지 묵은 것으로 표시되지 않는다."""
    result = usecase(
        zone("신선", 24.0),
        zone("묵음", 30.0, age=timedelta(hours=3)),
        zone("신선2", 25.5, age=timedelta(minutes=1)),
    ).execute("store-1")

    assert [(z.name, z.stale) for z in result.zones] == [
        ("신선", False),
        ("묵음", True),
        ("신선2", False),
    ]


def test_stale_zone_still_carries_its_value_and_time():
    """묵어도 값과 시각은 실린다 — 화면이 "3일 전 24.0도" 를 그릴 수 있게."""
    result = usecase(zone("1층 홀", 24.0, age=timedelta(days=3))).execute("store-1")

    assert result.zones[0].temp == 24.0
    assert result.zones[0].measured_at == (NOW - timedelta(days=3)).isoformat()


def test_store_scope_is_passed_through_to_the_query():
    """매장 경계는 조회가 건다 — 유즈케이스가 받은 것을 그대로 넘겨야 걸린다."""
    queries = FakeControlZoneQueries([])
    GetControlStatusUsecase(queries, clock=lambda: NOW).execute("store-42")

    assert queries.calls == ["store-42"]


def test_phase_is_constant():
    """probe·자동제어 철거 후 남은 값은 하나뿐이다. wire 계약이라 필드는 남는다."""
    assert usecase().execute("store-1").phase == "controlling"


def test_result_is_typed_not_a_loose_dict():
    """반환이 타입이라 필드 이름이 명세에 뜬다 — 전 판본은 손으로 쓴 클래스 + dict 였다."""
    result = usecase(zone("1층 홀", 24.0)).execute("store-1")

    assert isinstance(result, ControlStatusResult)
    assert set(result.model_dump()) == {"phase", "zones"}
    assert set(result.zones[0].model_dump()) == {"name", "temp", "stale", "measured_at"}
