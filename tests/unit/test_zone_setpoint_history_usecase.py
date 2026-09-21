"""구역 설정 이력 창구(`GET /mobile/zones/{zone_id}/setpoint-history`)의 단위 테스트.

여기서 재는 것은 **창구가 소유한 것들**이다: 창의 방향과 넓이를 어느 어휘로 접는가,
구역 부재와 빈 시간표를 가르는가, 창을 매장 벽시계로 접어 넘기는가, 그리고 도메인이 펼친
계단이 응답까지 모양을 지키는가.

**도메인 서비스를 대역으로 안 바꾼다.** 이 창구가 내는 값의 모양이 곧 그 펼치기의 결과라,
대역으로 갈면 응답이 계단을 닮았는지만 재고 계단인지는 못 잰다. 대신 시간표 저장소를
대역으로 두고 진짜 `ZoneScheduleService` 를 태운다 — 판정 세부(자정이 이기는 규칙 · 창
양 끝의 경계)는 `tests/unit/test_zone_schedule_service.py` 가 따로 진다.

**여기서 안 재는 것**: 오프셋 없는 시각의 거절(FastAPI 파라미터 타입이 주인이라 HTTP
경로에서 잰다)과 응답 바이트(`tests/wire/test_wire_mobile.py`).
"""

from datetime import datetime, time, timedelta, timezone
from uuid import UUID

import pytest

from app.common.clock import KST
from app.common.error import AppException, MobileErrorCode, ZoneErrorCode
from app.core.application.zone.schedule.get_zone_setpoint_history_usecase import (
    MAX_WINDOW,
    GetZoneSetpointHistoryUsecase,
)
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.models.zone.zone import Zone
from app.core.domain.services.zone.zone_schedule_service import ZoneScheduleService
from tests.conftest import FakeZoneRepository

STORE_ID = UUID("019700aa-0000-7000-8000-0000000000c1")
OTHER_STORE_ID = UUID("019700aa-0000-7000-8000-0000000000c2")
ZONE_ID = UUID("019700aa-0000-7000-8000-0000000000d1")

MONDAY = 1
TUESDAY = 2
# 2026-08-24 는 월요일이다. 요일 좌표가 답을 바꾸는 창구라 날짜를 그 주에서 고른다.
NOW = datetime(2026, 8, 24, 0, 0, tzinfo=timezone.utc)


class FakeZoneScheduleRepository:
    """시간표 포트 대역 — 심어 둔 전환점을 그대로 낸다. 읽기 슬롯 하나면 충분하다."""

    def __init__(self, schedules: list[ZoneSchedule] | None = None):
        self.schedules = list(schedules or [])

    def find_all(self, *, store_id: UUID, zone_id: UUID) -> list[ZoneSchedule]:
        return sorted(self.schedules, key=lambda schedule: (schedule.iso_weekday, schedule.at))


def _switch(at: time, setpoint_c: int | None, *, iso_weekday: int = MONDAY) -> ZoneSchedule:
    return ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=iso_weekday, at=at, setpoint_c=setpoint_c)


def _usecase(
    schedules: list[ZoneSchedule] | None = None, *, zone_store_id: UUID = STORE_ID
) -> GetZoneSetpointHistoryUsecase:
    zones = FakeZoneRepository()
    zones.create(Zone(id=ZONE_ID, store_id=zone_store_id, name="홀", created_at=NOW, updated_at=NOW))
    service = ZoneScheduleService(FakeZoneScheduleRepository(schedules))
    return GetZoneSetpointHistoryUsecase(zones, service)


def _kst(*, day: int, hour: int, minute: int = 0) -> datetime:
    """매장 벽시계로 본 2026-08 의 어느 날. 응답의 시각은 이 좌표로 나온다."""
    return datetime(2026, 8, day, hour, minute, tzinfo=KST)


def _steps(result) -> list[tuple[datetime, int | None]]:
    return [(step.at, step.setpoint_c) for step in result.steps]


# ---------------------------------------------------------------------------
# 펼치기
# ---------------------------------------------------------------------------


def test_a_window_without_a_switch_still_carries_the_value_that_ruled_its_start():
    """창 안에 전환점이 없어도 시작 값 한 칸이 나간다 — 없으면 화면이 창 왼쪽 끝을 못 그린다."""
    usecase = _usecase([_switch(time(7, 0), 23), _switch(time(20, 0), None)])

    result = usecase.execute(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        start=_kst(day=24, hour=12),
        end=_kst(day=24, hour=13),
    )

    assert _steps(result) == [(_kst(day=24, hour=12), 23)]
    assert result.zone_id == ZONE_ID


def test_a_window_across_midnight_carries_both_weekdays():
    """자정을 넘는 창은 두 요일이 이어진다 — 00:00 에 꺼지고 다음 날 시간표가 다시 연다."""
    usecase = _usecase([_switch(time(7, 0), 23), _switch(time(9, 0), 25, iso_weekday=TUESDAY)])

    result = usecase.execute(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        start=_kst(day=24, hour=22),
        end=_kst(day=25, hour=10),
    )

    assert _steps(result) == [
        (_kst(day=24, hour=22), 23),
        (_kst(day=25, hour=0), None),
        (_kst(day=25, hour=9), 25),
    ]


def test_an_off_switch_comes_out_as_a_step_without_a_value():
    """끄기 전환점은 값이 `None` 인 칸이다 — 빼면 꺼진 시간이 켜진 것으로 보인다."""
    usecase = _usecase([_switch(time(7, 0), 23), _switch(time(14, 30), None)])

    result = usecase.execute(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        start=_kst(day=24, hour=14),
        end=_kst(day=24, hour=15),
    )

    assert _steps(result) == [(_kst(day=24, hour=14), 23), (_kst(day=24, hour=14, minute=30), None)]


def test_the_window_is_folded_to_the_store_wall_clock():
    """UTC 로 온 창이 KST 좌표로 판정된다 — 안 접으면 자정 언저리에 요일이 하루 어긋난다."""
    # UTC 일요일 23:00 은 KST 월요일 08:00 이다. 접지 않으면 월요일 시간표를 못 만난다.
    usecase = _usecase([_switch(time(7, 0), 23)])

    result = usecase.execute(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        start=datetime(2026, 8, 23, 23, 0, tzinfo=timezone.utc),
        end=datetime(2026, 8, 24, 1, 0, tzinfo=timezone.utc),
    )

    assert _steps(result) == [(_kst(day=24, hour=8), 23)]


# ---------------------------------------------------------------------------
# 창 상한
# ---------------------------------------------------------------------------


def test_a_three_day_window_is_rejected():
    """사흘 창은 400 이다 — *"넓은 창에서는 계단을 안 그린다"* 를 서버가 든다."""
    usecase = _usecase([_switch(time(7, 0), 23)])

    with pytest.raises(AppException) as caught:
        usecase.execute(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            start=_kst(day=24, hour=0),
            end=_kst(day=27, hour=0),
        )

    assert caught.value.error_code is MobileErrorCode.MOBILE_SETPOINT_HISTORY_WINDOW_TOO_WIDE


def test_a_window_exactly_at_the_limit_passes():
    """상한 자체는 통과한다 — 경계를 배제로 걸면 앱이 이틀을 못 본다."""
    usecase = _usecase([_switch(time(7, 0), 23)])

    result = usecase.execute(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        start=_kst(day=24, hour=0),
        end=_kst(day=24, hour=0) + MAX_WINDOW,
    )

    assert result.steps[0].at == _kst(day=24, hour=0)


def test_a_flipped_window_is_rejected():
    """끝이 시작보다 앞이면 400 — 한 칸짜리 응답으로 접으면 화면이 뒤집힘을 못 배운다."""
    usecase = _usecase([_switch(time(7, 0), 23)])

    with pytest.raises(AppException) as caught:
        usecase.execute(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            start=_kst(day=24, hour=12),
            end=_kst(day=24, hour=11),
        )

    assert caught.value.error_code is MobileErrorCode.MOBILE_READING_WINDOW_INVALID


def test_an_empty_window_is_rejected():
    """길이 0 도 뒤집힌 것과 같다 — 창이 안 선다."""
    usecase = _usecase([_switch(time(7, 0), 23)])

    with pytest.raises(AppException) as caught:
        usecase.execute(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            start=_kst(day=24, hour=12),
            end=_kst(day=24, hour=12),
        )

    assert caught.value.error_code is MobileErrorCode.MOBILE_READING_WINDOW_INVALID


# ---------------------------------------------------------------------------
# 경계
# ---------------------------------------------------------------------------


def test_a_zone_of_another_store_is_not_found():
    """남의 매장 구역은 404 다 — 아예 없는 구역과 가르지 않는다."""
    usecase = _usecase([_switch(time(7, 0), 23)], zone_store_id=OTHER_STORE_ID)

    with pytest.raises(AppException) as caught:
        usecase.execute(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            start=_kst(day=24, hour=12),
            end=_kst(day=24, hour=13),
        )

    assert caught.value.error_code is ZoneErrorCode.ZONE_NOT_FOUND


def test_an_empty_schedule_is_not_a_missing_zone():
    """시간표가 빈 구역은 200 이고 첫 칸의 값이 없다 — 구역 부재와 뜻이 반대다."""
    usecase = _usecase([])

    result = usecase.execute(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        start=_kst(day=24, hour=12),
        end=_kst(day=24, hour=12) + timedelta(hours=1),
    )

    assert _steps(result) == [(_kst(day=24, hour=12), None)]
