"""매장 스케줄 판정 서비스.

resolve_schedule_state: occupied + setpoint 순수 판정 함수.
compute_setpoint_until: setpoint 오버라이드 만료 시각 계산.
strip_past_special_days: 과거(KST 기준) special_days 제거.

공통 규칙:
- 첫 줄: local = now.astimezone(ZoneInfo("Asia/Seoul")) — 이후 전부 KST 기준.
- 구간 비교: 반개구간 [open, close).
- 파싱 실패 → 안전 강하(occupied=False, setpoint=None) + 에러 로그. 크래시 금지.
- 우선순위 A(occupied): on 오버라이드 > special_days > closed_on_holidays > operating.hours.
- 우선순위 B(setpoint): setpoint 오버라이드 > peaks > default_c.
"""

import logging
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import holidays  # 순수계산(외부 IO 없음)이라 도메인 잔류 — 후에 HolidayPort화 검토

from app.core.domain.models.schedule import (
    ControlOverride,
    OperatingSchedule,
    ScheduleState,
    StoreSchedule,
)

logger = logging.getLogger(__name__)

_KST = ZoneInfo("Asia/Seoul")


def resolve_schedule_state(
    schedule: StoreSchedule,
    overrides: list[ControlOverride],
    now: datetime,
) -> ScheduleState:
    """occupied, setpoint 판정. 순수 함수 — now를 인자로 받으므로 시각 고정 테스트 가능.

    파싱 실패 시 안전 강하(occupied=False, setpoint=None) + 에러 로그. 크래시 금지.
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware (naive datetime 금지)")

    local = now.astimezone(_KST)

    try:
        return _do_resolve(schedule, overrides, local)
    except Exception:
        logger.error("resolve_schedule_state 안전 강하: 예외 발생", exc_info=True)
        return ScheduleState(occupied=False, setpoint=None)


def _do_resolve(
    schedule: StoreSchedule,
    overrides: list[ControlOverride],
    local: datetime,
) -> ScheduleState:
    active = _filter_active_overrides(overrides, local)

    # [하드 게이트] off 오버라이드 활성 → 즉시 정지
    if any(o.kind == "off" for o in active):
        return ScheduleState(occupied=False, setpoint=None)

    # A 레이어 — on 오버라이드 or 스케줄 기반 occupied 판정
    on_active = any(o.kind == "on" for o in active)
    occupied = on_active or _occupied_from_schedule(schedule, local)

    if not occupied:
        return ScheduleState(occupied=False, setpoint=None)

    # B 레이어 — setpoint 판정 (occupied=True 일 때만)
    setpoint = _setpoint_from_schedule(schedule, active, local)
    return ScheduleState(occupied=True, setpoint=setpoint)


def _filter_active_overrides(
    overrides: list[ControlOverride],
    local: datetime,
) -> list[ControlOverride]:
    """status='active' + effective_from<=now + (effective_until 없거나 now<effective_until)."""
    result = []
    for override in overrides:
        if override.status != "active":
            continue

        # effective_from 비교: naive이면 KST로 가정
        from_dt = override.effective_from
        if from_dt.tzinfo is None:
            from_dt = from_dt.replace(tzinfo=_KST)
        if from_dt > local:
            continue  # 아직 시작 전

        # setpoint는 반드시 effective_until이 있어야 함 (무기한 취급 금지)
        if override.kind == "setpoint" and override.effective_until is None:
            logger.error(
                "setpoint 오버라이드에 effective_until 없음 (id=%s): 무시합니다",
                override.id,
            )
            continue

        # effective_until 비교: 반개구간 [effective_from, effective_until)
        until_dt = override.effective_until
        if until_dt is not None:
            if until_dt.tzinfo is None:
                until_dt = until_dt.replace(tzinfo=_KST)
            if local >= until_dt:
                continue  # 만료됨

        result.append(override)
    return result


def _occupied_from_schedule(
    schedule: StoreSchedule,
    local: datetime,
) -> bool:
    """special_days > closed_on_holidays > operating.hours 순으로 occupied 판정."""
    today_str = local.date().isoformat()
    local_time = local.time().replace(second=0, microsecond=0)

    # 1순위: special_days
    for special in schedule.operating.special_days:
        if special.date == today_str:
            if special.kind == "closed":
                return False
            if special.kind == "custom":
                if special.open is None or special.close is None:
                    logger.error(
                        "special_day custom에 open/close 누락 (date=%s): 영업 없음으로 처리",
                        today_str,
                    )
                    return False
                return _in_half_open(local_time, special.open, special.close)

    # 2순위: closed_on_holidays
    if schedule.operating.closed_on_holidays:
        kr_holidays = holidays.country_holidays("KR", years=local.year)
        if local.date() in kr_holidays:
            return False

    # 3순위: operating.hours (요일별) — 다중 구간 전체 순회
    iso_day = local.isoweekday()  # 1=월~7=일
    for group in schedule.operating.hours:
        valid_days = [d for d in group.days if 1 <= d <= 7]
        if iso_day in valid_days:
            if _in_half_open(local_time, group.open, group.close):
                return True

    # 해당 시각·요일에 매칭되는 구간 없음 = 영업 외
    return False


def _setpoint_from_schedule(
    schedule: StoreSchedule,
    active: list[ControlOverride],
    local: datetime,
) -> float:
    """setpoint 오버라이드 > peaks > default_c 순으로 setpoint 결정."""
    # 1순위: setpoint 오버라이드
    for override in active:
        if override.kind == "setpoint":
            payload = override.payload or {}
            target_c = payload.get("target_temp_c")
            if target_c is not None:
                return float(target_c)

    # 2순위: peaks (첫 매칭 승 — 겹침 시 결정적 처리)
    local_time = local.time().replace(second=0, microsecond=0)
    for peak in schedule.temperature.peaks:
        if _in_half_open(local_time, peak.start, peak.end):
            return peak.target_c

    # 3순위: default_c
    return schedule.temperature.default_c


def _in_half_open(time_value: time, open_string: str, close_string: str) -> bool:
    """반개구간 [open, close). close="24:00" 허용 (자정 = 하루 끝)."""
    try:
        open_time = _parse_hhmm(open_string)
        if close_string == "24:00":
            return time_value >= open_time
        close_time = _parse_hhmm(close_string)
        return open_time <= time_value < close_time
    except (ValueError, AttributeError):
        logger.error(
            "시각 파싱 실패: open=%r close=%r", open_string, close_string, exc_info=True
        )
        return False


def _parse_hhmm(s: str) -> time:
    """'HH:MM' 문자열을 datetime.time으로 파싱."""
    hour, minute = s.split(":")
    return time(int(hour), int(minute))


# ---------------------------------------------------------------------------
# compute_setpoint_until — setpoint 오버라이드 만료 시각 계산
# ---------------------------------------------------------------------------

def strip_past_special_days(schedule: StoreSchedule, now: datetime) -> StoreSchedule:
    """오늘(KST) 이전 날짜의 special_days를 제거한 새 StoreSchedule을 반환.

    now는 timezone-aware여야 함 — KST로 변환 후 비교(컨테이너 TZ가 UTC라도
    KST 자정~09:00 구간에서 어제 날짜로 새는 것을 방지).
    변경 없으면(제거 대상 없으면) 원본 schedule을 그대로 반환.
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware (naive datetime 금지)")

    today_str = now.astimezone(_KST).date().isoformat()
    filtered = [
        sd for sd in schedule.operating.special_days
        if sd.date >= today_str
    ]
    if len(filtered) == len(schedule.operating.special_days):
        return schedule

    new_operating = OperatingSchedule(
        hours=schedule.operating.hours,
        special_days=filtered,
        closed_on_holidays=schedule.operating.closed_on_holidays,
    )
    return StoreSchedule(operating=new_operating, temperature=schedule.temperature)


def compute_setpoint_until(schedule: StoreSchedule, now: datetime) -> datetime:
    """now 이후 가장 가까운 영업 종료 시각을 반환.

    없으면 (24h 영업 / 이미 영업 종료 / 전체 휴무) → 그날 KST 자정(익일 00:00).
    다중 구간(브레이크타임 매장)은 전체 구간을 순회해 가장 가까운 종료 시각을 선택.
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")

    local = now.astimezone(_KST)
    today_str = local.date().isoformat()
    local_time = local.time().replace(second=0, microsecond=0)

    def midnight_today() -> datetime:
        next_day = local.date() + timedelta(days=1)
        return datetime(next_day.year, next_day.month, next_day.day, 0, 0, tzinfo=_KST)

    # special_days 먼저
    for special in schedule.operating.special_days:
        if special.date == today_str:
            if special.kind == "closed":
                return midnight_today()
            if special.kind == "custom" and special.close:
                if special.close == "24:00":
                    return midnight_today()
                close_time = _parse_hhmm(special.close)
                if local_time < close_time:
                    return local.replace(
                        hour=close_time.hour,
                        minute=close_time.minute,
                        second=0,
                        microsecond=0,
                    )
                return midnight_today()

    # closed_on_holidays
    if schedule.operating.closed_on_holidays:
        kr_holidays = holidays.country_holidays("KR", years=local.year)
        if local.date() in kr_holidays:
            return midnight_today()

    # operating.hours — 다중 구간 전체 순회, now 이후 가장 가까운 종료 시각 선택
    iso_day = local.isoweekday()
    candidates: list[datetime] = []
    for group in schedule.operating.hours:
        valid_days = [d for d in group.days if 1 <= d <= 7]
        if iso_day in valid_days:
            if group.close == "24:00":
                candidates.append(midnight_today())
            else:
                close_time = _parse_hhmm(group.close)
                if local_time < close_time:
                    candidates.append(
                        local.replace(
                            hour=close_time.hour,
                            minute=close_time.minute,
                            second=0,
                            microsecond=0,
                        )
                    )

    if candidates:
        return min(candidates)

    return midnight_today()
