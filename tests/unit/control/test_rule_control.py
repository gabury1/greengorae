"""규칙 기반 자동제어 순수 로직 테스트 (phase 머신 · 밴드 · 주방 FSM).

준형 스펙 `docs/superpowers/specs/2026-07-11-rule-based-auto-control-design.md` 기준.
시각 고정(KST/UTC) 순수 함수 테스트.
"""
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.core.domain.models.schedule import (
    StoreSchedule, OperatingSchedule, OperatingHourGroup, SpecialDay,
    TemperatureSchedule,
)
from app.core.domain.services.rule_control import (
    Phase, resolve_phase, band_decision, target_follow_decision,
    kitchen_fsm_step, KitchenState,
)

KST = ZoneInfo("Asia/Seoul")
UTC = timezone.utc


def _sched(hours, special=None, holidays=False):
    return StoreSchedule(
        operating=OperatingSchedule(
            hours=hours, special_days=special or [], closed_on_holidays=holidays,
        ),
        temperature=TemperatureSchedule(default_c=23.0),
    )


# 월~금 07:00-20:00 (브레이크 14:30-16:00), 토 10:00-20:00
_WEEKDAY = _sched([
    OperatingHourGroup(days=[1, 2, 3, 4, 5], open="07:00", close="14:30"),
    OperatingHourGroup(days=[1, 2, 3, 4, 5], open="16:00", close="20:00"),
    OperatingHourGroup(days=[6], open="10:00", close="20:00"),
])


def _kst(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm, tzinfo=KST).astimezone(UTC)  # run_cycle는 UTC를 넘김


# ─────────────────────────── Phase 머신 ───────────────────────────
class TestResolvePhase:
    # 2026-07-13 = 월요일
    def test_before_pre_open_is_closed(self):
        assert resolve_phase(_WEEKDAY, _kst(2026, 7, 13, 6, 49), 10, 30) == Phase.CLOSED

    def test_pre_open_window(self):
        # 오픈(07:00) 10분 전 = 06:50
        assert resolve_phase(_WEEKDAY, _kst(2026, 7, 13, 6, 50), 10, 30) == Phase.PRE_OPEN
        assert resolve_phase(_WEEKDAY, _kst(2026, 7, 13, 6, 59), 10, 30) == Phase.PRE_OPEN

    def test_open(self):
        assert resolve_phase(_WEEKDAY, _kst(2026, 7, 13, 7, 0), 10, 30) == Phase.OPEN
        assert resolve_phase(_WEEKDAY, _kst(2026, 7, 13, 12, 0), 10, 30) == Phase.OPEN

    def test_break_is_pre_open_then_closed_then_open(self):
        # 브레이크 14:30-16:00: 마감 30분전(14:00)부터 PRE_CLOSE, 14:30 이후 CLOSED,
        # 재오픈(16:00) 10분전(15:50)부터 PRE_OPEN
        assert resolve_phase(_WEEKDAY, _kst(2026, 7, 13, 14, 5), 10, 30) == Phase.PRE_CLOSE
        assert resolve_phase(_WEEKDAY, _kst(2026, 7, 13, 14, 45), 10, 30) == Phase.CLOSED
        assert resolve_phase(_WEEKDAY, _kst(2026, 7, 13, 15, 50), 10, 30) == Phase.PRE_OPEN
        assert resolve_phase(_WEEKDAY, _kst(2026, 7, 13, 16, 30), 10, 30) == Phase.OPEN

    def test_pre_close_and_closed(self):
        # 마감 20:00, 30분전=19:30
        assert resolve_phase(_WEEKDAY, _kst(2026, 7, 13, 19, 30), 10, 30) == Phase.PRE_CLOSE
        assert resolve_phase(_WEEKDAY, _kst(2026, 7, 13, 20, 0), 10, 30) == Phase.CLOSED
        assert resolve_phase(_WEEKDAY, _kst(2026, 7, 13, 23, 0), 10, 30) == Phase.CLOSED

    def test_saturday_opens_10(self):
        # 2026-07-11 = 토요일
        assert resolve_phase(_WEEKDAY, _kst(2026, 7, 11, 6, 55), 10, 30) == Phase.CLOSED
        assert resolve_phase(_WEEKDAY, _kst(2026, 7, 11, 9, 50), 10, 30) == Phase.PRE_OPEN

    def test_sunday_closed_all_day(self):
        # 2026-07-12 = 일요일 (hours에 7 없음)
        assert resolve_phase(_WEEKDAY, _kst(2026, 7, 12, 12, 0), 10, 30) == Phase.CLOSED

    def test_special_day_closed(self):
        s = _sched(
            [OperatingHourGroup(days=[1, 2, 3, 4, 5], open="07:00", close="20:00")],
            special=[SpecialDay(date="2026-07-13", kind="closed", label="특휴")],
        )
        assert resolve_phase(s, _kst(2026, 7, 13, 12, 0), 10, 30) == Phase.CLOSED

    def test_special_day_custom_hours(self):
        s = _sched(
            [OperatingHourGroup(days=[1, 2, 3, 4, 5], open="07:00", close="20:00")],
            special=[SpecialDay(date="2026-07-13", kind="custom", open="10:00", close="20:00")],
        )
        # 평소 07:00이지만 특일은 10:00 오픈 → 06:50엔 CLOSED, 09:50엔 PRE_OPEN
        assert resolve_phase(s, _kst(2026, 7, 13, 6, 50), 10, 30) == Phase.CLOSED
        assert resolve_phase(s, _kst(2026, 7, 13, 9, 50), 10, 30) == Phase.PRE_OPEN


# ─────────────────────────── 밴드 제어 ───────────────────────────
class TestBandDecision:
    def test_above_band_cools(self):
        assert band_decision(24.0, 23.0, 1.0) == ("COOL", 23.0)
        assert band_decision(24.5, 23.0, 1.0) == ("COOL", 23.0)

    def test_below_band_fans(self):
        assert band_decision(22.0, 23.0, 1.0) == ("FAN", None)
        assert band_decision(21.0, 23.0, 1.0) == ("FAN", None)

    def test_within_band_holds(self):
        assert band_decision(23.0, 23.0, 1.0) is None
        assert band_decision(23.5, 23.0, 1.0) is None


# ─────────────────── 실온 목표 추종 setpoint 제어 ───────────────────
class TestTargetFollow:
    # target=23, deadband=1, step=2, min=18
    def _d(self, T, prev, cur):
        return target_follow_decision(T, prev, 23.0, cur, 1.0, 2, 18)

    def test_too_warm_not_falling_pushes_colder(self):
        # 24℃(목표+1)인데 안 떨어짐(24≥23) → 23-2=21로 하향
        assert self._d(24.0, 23.0, 23) == ("COOL", 21)

    def test_keeps_pushing_step_by_step(self):
        assert self._d(25.0, 24.0, 21) == ("COOL", 19)   # 21-2
        assert self._d(25.0, 25.0, 19) == ("COOL", 18)   # 19-2=17→min 18
        assert self._d(25.0, 25.0, 18) == ("COOL", 18)   # 이미 최저

    def test_falling_holds_current_aggressive(self):
        # 24℃지만 25→24로 떨어지는 중 → 현 세기(19) 유지, 오버슛 방지
        assert self._d(24.0, 25.0, 19) == ("COOL", 19)

    def test_reached_target_relaxes_back(self):
        # 23℃(목표 도달), 공격적 19였음 → 21로 완화(목표쪽)
        assert self._d(23.0, 24.0, 19) == ("COOL", 21)
        # 목표에서 이미 목표 setpoint면 유지
        assert self._d(23.0, 23.0, 23) == (None, None)

    def test_overcooled_fans(self):
        # 21℃(목표-2, 즉 목표-deadband 밑) → 송풍
        assert self._d(21.0, 22.0, 19) == ("FAN", None)

    def test_slightly_warm_within_band_holds(self):
        # 23.5℃ (목표~목표+1 사이) → 유지
        assert self._d(23.5, 23.4, 23) == (None, None)


# ─────────────────────────── 주방 CLOSED FSM ───────────────────────────
class TestKitchenFsm:
    def _cfg(self):
        return dict(hot=28.0, cool_done=25.0, target=22, vent=timedelta(minutes=30))

    def test_idle_below_hot_no_action(self):
        st = KitchenState(phase="IDLE", vent_started=None)
        action, new = kitchen_fsm_step(st, 27.0, _kst(2026, 7, 13, 22, 0), **self._cfg())
        assert action is None
        assert new.phase == "IDLE"

    def test_hot_triggers_cooling(self):
        st = KitchenState(phase="IDLE", vent_started=None)
        action, new = kitchen_fsm_step(st, 28.0, _kst(2026, 7, 13, 22, 0), **self._cfg())
        assert action == ("COOL", 22, "HIGH")
        assert new.phase == "COOLING"

    def test_cooling_to_venting_at_cool_done(self):
        st = KitchenState(phase="COOLING", vent_started=None)
        now = _kst(2026, 7, 13, 22, 30)
        action, new = kitchen_fsm_step(st, 25.0, now, **self._cfg())
        assert action == ("FAN", None, "HIGH")
        assert new.phase == "VENTING"
        assert new.vent_started == now

    def test_venting_holds_before_30min(self):
        start = _kst(2026, 7, 13, 22, 30)
        st = KitchenState(phase="VENTING", vent_started=start)
        action, new = kitchen_fsm_step(st, 24.0, start + timedelta(minutes=20), **self._cfg())
        assert action is None
        assert new.phase == "VENTING"

    def test_venting_offs_after_30min(self):
        start = _kst(2026, 7, 13, 22, 30)
        st = KitchenState(phase="VENTING", vent_started=start)
        action, new = kitchen_fsm_step(st, 24.0, start + timedelta(minutes=30), **self._cfg())
        assert action == ("OFF", None, None)
        assert new.phase == "IDLE"

    def test_reheat_reenters_cooling_from_venting(self):
        st = KitchenState(phase="VENTING", vent_started=_kst(2026, 7, 13, 22, 30))
        action, new = kitchen_fsm_step(st, 28.5, _kst(2026, 7, 13, 22, 40), **self._cfg())
        assert action == ("COOL", 22, "HIGH")
        assert new.phase == "COOLING"
