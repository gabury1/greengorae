"""control_phase.resolve_store_phase 단위 테스트 — 시각 고정 순수 함수 검증.

스펙: docs/superpowers/specs/2026-07-11-rule-based-auto-control-design.md §3
- PRE_OPEN  = [open−10분, open)
- OPEN      = [open, close−30분)
- PRE_CLOSE = [close−30분, close)
- CLOSED    = 그 외
우선순위(중첩 시): OPEN > PRE_CLOSE > PRE_OPEN > CLOSED
(이미 영업 중이면 다음 구간 예열 블라스트가 필요 없다)
"""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.core.domain.models.control.enums.store_phase import StorePhase
from app.core.domain.models.store.values.schedule import (
    OperatingHourGroup,
    OperatingSchedule,
    SpecialDay,
    StoreSchedule,
)
from app.core.domain.services.control.control_phase_service import resolve_store_phase

_KST = ZoneInfo("Asia/Seoul")


def _kst(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm, tzinfo=_KST)


def _schedule(hours: list[OperatingHourGroup], **operating_kwargs) -> StoreSchedule:
    return StoreSchedule(
        operating=OperatingSchedule(hours=hours, **operating_kwargs),
    )


# 2026-07-10은 금요일(isoweekday=5)
_FRI = dict(y=2026, m=7, d=10)
_ALL_DAYS = [1, 2, 3, 4, 5, 6, 7]


def _standard_schedule() -> StoreSchedule:
    """10:00~21:00 매일 영업."""
    return _schedule([OperatingHourGroup(days=_ALL_DAYS, open="10:00", close="21:00")])


class TestStandardDay:
    @pytest.mark.parametrize(
        "hh,mm,expected",
        [
            (9, 49, StorePhase.CLOSED),  # pre-open 직전
            (9, 50, StorePhase.PRE_OPEN),  # open−10분 정각 (포함)
            (9, 59, StorePhase.PRE_OPEN),
            (10, 0, StorePhase.OPEN),  # open 정각
            (14, 0, StorePhase.OPEN),
            (20, 29, StorePhase.OPEN),
            (20, 30, StorePhase.PRE_CLOSE),  # close−30분 정각 (포함)
            (20, 59, StorePhase.PRE_CLOSE),
            (21, 0, StorePhase.CLOSED),  # close 정각 (반개구간)
            (23, 0, StorePhase.CLOSED),
            (3, 0, StorePhase.CLOSED),
        ],
    )
    def test_phase_boundaries(self, hh, mm, expected):
        now = _kst(2026, 7, 10, hh, mm)
        assert resolve_store_phase(_standard_schedule(), now) == expected

    def test_utc_input_converted_to_kst(self):
        # 2026-07-10 09:55 KST == 00:55 UTC
        now = datetime(2026, 7, 10, 0, 55, tzinfo=ZoneInfo("UTC"))
        assert resolve_store_phase(_standard_schedule(), now) == StorePhase.PRE_OPEN

    def test_naive_now_raises(self):
        with pytest.raises(ValueError):
            resolve_store_phase(_standard_schedule(), datetime(2026, 7, 10, 12, 0))


class TestMidnightClose:
    def test_close_2400(self):
        schedule = _schedule(
            [
                OperatingHourGroup(
                    days=_ALL_DAYS,
                    open="15:00",
                    close="24:00",
                )
            ]
        )
        assert resolve_store_phase(schedule, _kst(2026, 7, 10, 23, 29)) == StorePhase.OPEN
        assert (
            resolve_store_phase(
                schedule,
                _kst(
                    2026,
                    7,
                    10,
                    23,
                    30,
                ),
            )
            == StorePhase.PRE_CLOSE
        )
        assert (
            resolve_store_phase(
                schedule,
                _kst(
                    2026,
                    7,
                    10,
                    23,
                    59,
                ),
            )
            == StorePhase.PRE_CLOSE
        )
        # 자정(익일 00:00)은 CLOSED
        assert resolve_store_phase(schedule, _kst(2026, 7, 11, 0, 0)) == StorePhase.CLOSED


class TestBreakTime:
    def _two_intervals(self) -> StoreSchedule:
        return _schedule(
            [
                OperatingHourGroup(days=_ALL_DAYS, open="10:00", close="15:00"),
                OperatingHourGroup(days=_ALL_DAYS, open="17:00", close="21:00"),
            ]
        )

    def test_between_intervals_closed(self):
        assert (
            resolve_store_phase(
                self._two_intervals(),
                _kst(
                    2026,
                    7,
                    10,
                    15,
                    30,
                ),
            )
            == StorePhase.CLOSED
        )
        assert (
            resolve_store_phase(
                self._two_intervals(),
                _kst(
                    2026,
                    7,
                    10,
                    16,
                    0,
                ),
            )
            == StorePhase.CLOSED
        )

    def test_each_interval_gets_pre_open_and_pre_close(self):
        s = self._two_intervals()
        assert (
            resolve_store_phase(
                s,
                _kst(
                    2026,
                    7,
                    10,
                    14,
                    30,
                ),
            )
            == StorePhase.PRE_CLOSE
        )  # 1구간 마감 전
        assert (
            resolve_store_phase(
                s,
                _kst(
                    2026,
                    7,
                    10,
                    16,
                    50,
                ),
            )
            == StorePhase.PRE_OPEN
        )  # 2구간 예열
        assert resolve_store_phase(s, _kst(2026, 7, 10, 17, 0)) == StorePhase.OPEN
        assert resolve_store_phase(s, _kst(2026, 7, 10, 20, 30)) == StorePhase.PRE_CLOSE

    def test_tight_gap_open_wins_over_next_pre_open(self):
        """구간 간격 < 10분이면 앞 구간 영업 상태가 다음 구간 PRE_OPEN보다 우선."""
        s = _schedule(
            [
                OperatingHourGroup(days=_ALL_DAYS, open="10:00", close="15:00"),
                OperatingHourGroup(days=_ALL_DAYS, open="15:05", close="21:00"),
            ]
        )
        # 14:56은 구간1 PRE_CLOSE(14:30~15:00)이면서 구간2 PRE_OPEN(14:55~15:05)
        assert resolve_store_phase(s, _kst(2026, 7, 10, 14, 56)) == StorePhase.PRE_CLOSE


class TestShortInterval:
    def test_interval_shorter_than_pre_close_has_no_open(self):
        """영업 20분짜리 구간: PRE_CLOSE 시작 = max(open, close−30) = open."""
        s = _schedule([OperatingHourGroup(days=_ALL_DAYS, open="10:00", close="10:20")])
        assert resolve_store_phase(s, _kst(2026, 7, 10, 10, 0)) == StorePhase.PRE_CLOSE
        assert resolve_store_phase(s, _kst(2026, 7, 10, 10, 19)) == StorePhase.PRE_CLOSE
        assert resolve_store_phase(s, _kst(2026, 7, 10, 10, 20)) == StorePhase.CLOSED


class TestSpecialDaysAndHolidays:
    def test_special_closed_day_is_closed_all_day(self):
        s = _schedule(
            [OperatingHourGroup(days=_ALL_DAYS, open="10:00", close="21:00")],
            special_days=[SpecialDay(date="2026-07-10", kind="closed")],
        )
        assert resolve_store_phase(s, _kst(2026, 7, 10, 12, 0)) == StorePhase.CLOSED
        assert resolve_store_phase(s, _kst(2026, 7, 10, 9, 55)) == StorePhase.CLOSED

    def test_special_custom_day_overrides_hours(self):
        s = _schedule(
            [OperatingHourGroup(days=_ALL_DAYS, open="10:00", close="21:00")],
            special_days=[
                SpecialDay(
                    date="2026-07-10",
                    kind="custom",
                    open="12:00",
                    close="18:00",
                )
            ],
        )
        assert resolve_store_phase(s, _kst(2026, 7, 10, 10, 30)) == StorePhase.CLOSED
        assert resolve_store_phase(s, _kst(2026, 7, 10, 11, 50)) == StorePhase.PRE_OPEN
        assert resolve_store_phase(s, _kst(2026, 7, 10, 12, 0)) == StorePhase.OPEN
        assert resolve_store_phase(s, _kst(2026, 7, 10, 17, 30)) == StorePhase.PRE_CLOSE
        assert resolve_store_phase(s, _kst(2026, 7, 10, 18, 0)) == StorePhase.CLOSED

    def test_holiday_closed_when_flag_set(self):
        # 2026-08-15 광복절(토)
        s = _schedule(
            [OperatingHourGroup(days=_ALL_DAYS, open="10:00", close="21:00")],
            closed_on_holidays=True,
        )
        assert resolve_store_phase(s, _kst(2026, 8, 15, 12, 0)) == StorePhase.CLOSED

    def test_holiday_open_when_flag_unset(self):
        s = _schedule(
            [OperatingHourGroup(days=_ALL_DAYS, open="10:00", close="21:00")],
            closed_on_holidays=False,
        )
        assert resolve_store_phase(s, _kst(2026, 8, 15, 12, 0)) == StorePhase.OPEN


class TestNoMatchingDay:
    def test_day_without_hours_is_closed(self):
        # 월~금만 영업, 2026-07-12는 일요일
        s = _schedule(
            [
                OperatingHourGroup(
                    days=[1, 2, 3, 4, 5],
                    open="10:00",
                    close="21:00",
                )
            ]
        )
        assert resolve_store_phase(s, _kst(2026, 7, 12, 12, 0)) == StorePhase.CLOSED

    def test_empty_hours_is_closed(self):
        assert (
            resolve_store_phase(
                _schedule([]),
                _kst(
                    2026,
                    7,
                    10,
                    12,
                    0,
                ),
            )
            == StorePhase.CLOSED
        )
