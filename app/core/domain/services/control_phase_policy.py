"""매장 phase 판정 — 영업 스케줄을 PRE_OPEN/OPEN/PRE_CLOSE/CLOSED로 변환하는 순수 함수.

스펙 §3. 공통 규칙은 store_schedule.py와 동일:
- 첫 줄에서 KST 변환, 반개구간, 파싱 실패 시 안전 강하(CLOSED) + 에러 로그.
- 오늘의 영업 구간 우선순위: special_days > closed_on_holidays > operating.hours.
- 중첩 시 우선순위: OPEN > PRE_CLOSE > PRE_OPEN > CLOSED
  (이미 영업 중이면 다음 구간 예열이 필요 없다.)
"""
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import holidays  # 순수계산(외부 IO 없음) — store_schedule.py와 동일한 도메인 잔류 결정

from app.core.domain.models.rule_control import StorePhase
from app.core.domain.models.schedule import StoreSchedule

logger = logging.getLogger(__name__)

_KST = ZoneInfo("Asia/Seoul")

PRE_OPEN_MINUTES = 10
PRE_CLOSE_MINUTES = 30


def resolve_store_phase(
    schedule: StoreSchedule,
    now: datetime,
    *,
    pre_open_minutes: int = PRE_OPEN_MINUTES,
    pre_close_minutes: int = PRE_CLOSE_MINUTES,
) -> StorePhase:
    """now가 속한 매장 phase를 반환. 순수 함수 — 시각 고정 테스트 가능.

    파싱 실패 시 안전 강하(CLOSED) + 에러 로그. 크래시 금지.
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware (naive datetime 금지)")

    local = now.astimezone(_KST)
    try:
        return _do_resolve(schedule, local, pre_open_minutes, pre_close_minutes)
    except Exception:
        logger.error("resolve_store_phase 안전 강하: 예외 발생", exc_info=True)
        return StorePhase.CLOSED


def _do_resolve(
    schedule: StoreSchedule,
    local: datetime,
    pre_open_minutes: int,
    pre_close_minutes: int,
) -> StorePhase:
    intervals = _today_intervals(schedule, local)
    if not intervals:
        return StorePhase.CLOSED

    minute_of_day = local.hour * 60 + local.minute

    # 우선순위 1: OPEN — [open, max(open, close−30))
    for open_m, close_m in intervals:
        open_end = max(open_m, close_m - pre_close_minutes)
        if open_m <= minute_of_day < open_end:
            return StorePhase.OPEN

    # 우선순위 2: PRE_CLOSE — [max(open, close−30), close)
    for open_m, close_m in intervals:
        pre_close_start = max(open_m, close_m - pre_close_minutes)
        if pre_close_start <= minute_of_day < close_m:
            return StorePhase.PRE_CLOSE

    # 우선순위 3: PRE_OPEN — [open−10, open). 자정 이전으로 넘어가는 예열은 그날 00:00로 clamp.
    for open_m, _close_m in intervals:
        pre_open_start = max(0, open_m - pre_open_minutes)
        if pre_open_start <= minute_of_day < open_m:
            return StorePhase.PRE_OPEN

    return StorePhase.CLOSED


def _today_intervals(schedule: StoreSchedule, local: datetime) -> list[tuple[int, int]]:
    """오늘의 영업 구간을 (open분, close분) 리스트로 반환. close="24:00" → 1440.

    special_days > closed_on_holidays > operating.hours (store_schedule.py와 동일 우선순위).
    """
    today_str = local.date().isoformat()

    # 1순위: special_days
    for special in schedule.operating.special_days:
        if special.date == today_str:
            if special.kind == "closed":
                return []
            if special.kind == "custom":
                if special.open is None or special.close is None:
                    logger.error(
                        "special_day custom에 open/close 누락 (date=%s): 영업 없음 처리",
                        today_str,
                    )
                    return []
                return [(_parse_minutes(special.open), _parse_minutes(special.close))]

    # 2순위: closed_on_holidays
    if schedule.operating.closed_on_holidays:
        kr_holidays = holidays.country_holidays("KR", years=local.year)
        if local.date() in kr_holidays:
            return []

    # 3순위: operating.hours (요일별, 다중 구간)
    iso_day = local.isoweekday()
    intervals: list[tuple[int, int]] = []
    for group in schedule.operating.hours:
        valid_days = [d for d in group.days if 1 <= d <= 7]
        if iso_day in valid_days:
            intervals.append((_parse_minutes(group.open), _parse_minutes(group.close)))
    intervals.sort()
    return intervals


def _parse_minutes(s: str) -> int:
    """'HH:MM' 또는 '24:00' → 분(0~1440)."""
    if s == "24:00":
        return 1440
    hour, minute = s.split(":")
    return int(hour) * 60 + int(minute)


def today_close_at(schedule: StoreSchedule, now: datetime) -> datetime | None:
    """now 이후 가장 가까운 오늘의 영업 종료 시각(KST). 없으면 None.

    CLOSED 진입 엣지 판정 보조용 (다중 구간 지원).
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    local = now.astimezone(_KST)
    minute_of_day = local.hour * 60 + local.minute
    candidates = [
        close_m for _open_m, close_m in _today_intervals(schedule, local)
        if close_m > minute_of_day
    ]
    if not candidates:
        return None
    close_m = min(candidates)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight + timedelta(minutes=close_m)
