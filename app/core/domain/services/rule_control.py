"""규칙 기반 자동제어 순수 로직 — phase 머신 · 밴드 제어 · 주방 과열 FSM.

준형 스펙 `docs/superpowers/specs/2026-07-11-rule-based-auto-control-design.md` 구현.
모두 `now`(tz-aware)를 인자로 받는 순수 함수 — 시각 고정 테스트 가능.
W행렬/probe(`decide()`)를 대체한다.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import Enum
from typing import Optional
from zoneinfo import ZoneInfo

import holidays

from app.core.domain.models.schedule import StoreSchedule

_KST = ZoneInfo("Asia/Seoul")


class Phase(str, Enum):
    PRE_OPEN = "PRE_OPEN"    # [open-N분, open)  — 예열 냉방
    OPEN = "OPEN"            # [open, close-M분) — 밴드 제어
    PRE_CLOSE = "PRE_CLOSE"  # [close-M분, close) — 송풍(드라이)
    CLOSED = "CLOSED"        # 그 외 — OFF + 주방 과열 감시


# ─────────────────────────── 영업 구간 추출 ───────────────────────────
def _to_min(t: time) -> int:
    return t.hour * 60 + t.minute


def _parse(s: str) -> int:
    """"HH:MM" → 분. "24:00" = 1440(하루 끝)."""
    if s == "24:00":
        return 1440
    hh, mm = s.split(":")
    return int(hh) * 60 + int(mm)


def todays_intervals(schedule: StoreSchedule, local_date: date) -> list[tuple[int, int]]:
    """그 날짜(KST)의 영업 구간 [(open분, close분), ...]. 휴무면 빈 리스트.

    우선순위: special_days > closed_on_holidays > operating.hours (resolve_schedule_state와 동일).
    브레이크타임 = 같은 요일 다중 구간(여러 튜플).
    """
    op = schedule.operating
    today_str = local_date.isoformat()

    # 1순위: special_days
    for sp in op.special_days:
        if sp.date == today_str:
            if sp.kind == "closed":
                return []
            if sp.kind == "custom":
                if sp.open is None or sp.close is None:
                    return []
                return [(_parse(sp.open), _parse(sp.close))]

    # 2순위: 공휴일 휴무
    if op.closed_on_holidays:
        if local_date in holidays.country_holidays("KR", years=local_date.year):
            return []

    # 3순위: 요일별 영업시간 (다중 구간 = 브레이크)
    iso_day = local_date.isoweekday()  # 1=월~7=일
    out: list[tuple[int, int]] = []
    for g in op.hours:
        if iso_day in g.days:
            out.append((_parse(g.open), _parse(g.close)))
    return sorted(out)


def resolve_phase(
    schedule: StoreSchedule,
    now: datetime,
    pre_open_minutes: int,
    pre_close_minutes: int,
) -> Phase:
    """현재 시각의 phase. now는 tz-aware(보통 UTC) — 내부에서 KST로 변환."""
    local = now.astimezone(_KST)
    cur = local.hour * 60 + local.minute
    intervals = todays_intervals(schedule, local.date())

    for open_m, close_m in intervals:
        if open_m - pre_open_minutes <= cur < open_m:
            return Phase.PRE_OPEN
        if open_m <= cur < close_m - pre_close_minutes:
            return Phase.OPEN
        if close_m - pre_close_minutes <= cur < close_m:
            return Phase.PRE_CLOSE
    return Phase.CLOSED


# ─────────────────────────── OPEN 밴드 제어 ───────────────────────────
def band_decision(
    temp: float, setpoint: float, deadband: float
) -> Optional[tuple[str, Optional[float]]]:
    """(구) 자기 zone 밴드 판정 — target_follow_decision으로 대체됨. 참조용 보존.

    T ≥ S+deadband → ("COOL", S) / T ≤ S-deadband → ("FAN", None) / 그 사이 → None(관망).
    """
    if temp >= setpoint + deadband:
        return ("COOL", setpoint)
    if temp <= setpoint - deadband:
        return ("FAN", None)
    return None


def target_follow_decision(
    temp: float,
    prev_temp: Optional[float],
    target: float,
    cur_setpoint: Optional[int],
    deadband: float,
    step: int,
    min_setpoint: int,
) -> tuple[Optional[str], Optional[int]]:
    """실온 목표(target) 추종 setpoint 제어 — 리모컨 온도를 실온이 목표에 닿을 때까지 조절.

    핵심: 리모컨 온도는 "목표"가 아니라 냉방 세기의 프록시다. 실온이 목표+deadband를
    넘고 안 떨어지면 발행 setpoint를 step씩 내려(min_setpoint까지) 압축기를 더 세게 돌린다.
    목표에 닿으면 setpoint를 목표로 완화, 과냉(목표-deadband 밑)이면 FAN.

    반환: (mode, setpoint)
      ("COOL", sp) 발행 / ("FAN", None) 발행 / (None, None) 관망(유지)
    cur_setpoint = 직전에 발행한 COOL setpoint (없으면 target으로 간주).
    """
    if cur_setpoint is None:
        cur_setpoint = int(round(target))
    # 과냉 — 목표-deadband 밑 → 송풍(압축기 정지)
    if temp <= target - deadband:
        return ("FAN", None)
    # 너무 더움 — 목표+deadband 이상: 안 떨어지면 setpoint 하향(더 세게)
    if temp >= target + deadband:
        falling = prev_temp is not None and temp < prev_temp - 0.05
        if falling:
            return ("COOL", cur_setpoint)   # 내려가는 중 → 현 세기 유지(오버슛 방지)
        return ("COOL", max(min_setpoint, cur_setpoint - step))
    # 목표 도달(≤target) → 공격적 냉방 되돌림(setpoint를 목표쪽으로 완화)
    if temp <= target:
        new_sp = min(int(round(target)), cur_setpoint + step)
        if new_sp != cur_setpoint:
            return ("COOL", new_sp)
        return (None, None)
    # 살짝 더움(target < T < target+deadband) → 유지
    return (None, None)


# ─────────────────────────── 주방 CLOSED FSM ───────────────────────────
@dataclass(frozen=True)
class KitchenState:
    phase: str = "IDLE"   # IDLE | COOLING | VENTING
    vent_started: Optional[datetime] = None


def kitchen_fsm_step(
    state: KitchenState,
    temp: float,
    now: datetime,
    *,
    hot: float,
    cool_done: float,
    target: int,
    vent: timedelta,
) -> tuple[Optional[tuple], KitchenState]:
    """마감 후 주방 과열 감시 3-상태 FSM.

    IDLE    : T≥hot → COOL(target) HIGH → COOLING
    COOLING : T≤cool_done → FAN → VENTING(vent_started 기록)
    VENTING : vent 경과 → OFF → IDLE
    재과열(T≥hot)은 어느 상태서든 COOLING 재진입.
    반환 action: ("COOL",temp,"HIGH") | ("FAN",None,"HIGH") | ("OFF",None,None) | None(무행동)
    """
    if temp >= hot:                                  # 재과열 우선
        return ("COOL", target, "HIGH"), KitchenState("COOLING", None)
    if state.phase == "COOLING" and temp <= cool_done:
        return ("FAN", None, "HIGH"), KitchenState("VENTING", now)
    if state.phase == "VENTING":
        if state.vent_started is not None and now - state.vent_started >= vent:
            return ("OFF", None, None), KitchenState("IDLE", None)
        return None, state
    return None, state
