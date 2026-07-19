#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Service   [폴더: domain/services]
# 왜 이 레이어인가: 매장 스케줄로부터 occupied/setpoint 및 오버라이드 만료 시각을
#   '판정'하는 순수 비즈니스 규칙만 담는다. now를 인자로 받아 시각을 외부에서 주입받고
#   (부작용 없음), DB·MQTT·HTTP 어떤 I/O도 직접 하지 않는다. 프레임워크를 갈아끼워도
#   규칙 자체는 불변 — 그래서 도메인 서비스다.
# 의존 규칙: domain은 안쪽 끝. 바깥(application·adapters·ports)을 import하면 안 되고
#   프레임워크(fastapi/sqlalchemy 등) 의존도 0이어야 한다.
# 경계 점검: ✅ import는 stdlib(logging·datetime·zoneinfo)와 동일 도메인 모델
#   (app.core.domain.models.schedule)뿐 — 어댑터/포트/프레임워크 참조 없음. `holidays`(line 18)는
#   외부 IO 없는 순수 공휴일 계산 라이브러리라 도메인 잔류가 정당(파일 주석도 명시);
#   만약 이 라이브러리가 네트워크로 공휴일을 받아오게 되면 HolidayPort로 뽑아 역전해야 한다.
#   logging은 크로스커팅이라 도메인에서도 허용 관례.
#═══════════════════════════════════════════════════════
"""매장 스케줄 판정 서비스.

목적: 매장 운영 스케줄 + 제어 오버라이드로부터 "지금 사람이 있나(occupied)"와
"목표 온도(setpoint)"를 결정하는 순수 판정 로직. 또한 setpoint 오버라이드의
만료 시각(영업 종료 시점)을 계산한다.

핵심 책임:
- resolve_schedule_state: occupied + setpoint 순수 판정 (예외는 안전 강하로 흡수).
- compute_setpoint_until: now 이후 가장 가까운 영업 종료 시각 산출.

주요 협력자: 도메인 모델(StoreSchedule / ControlOverride / ScheduleState)만 소비하고,
값을 돌려줄 뿐 아무 어댑터/포트도 호출하지 않는다. 시각·공휴일 같은 외부 요인은
now 인자와 순수 계산 라이브러리(holidays)로만 반영한다.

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
    # naive datetime은 KST 변환이 모호(로컬 tz 추정) → 계약으로 금지, 조기 실패시킨다.
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware (naive datetime 금지)")

    local = now.astimezone(_KST)

    # 어떤 판정 예외도 제어 루프를 죽이면 안 됨 → 광범위 catch 후 안전 강하(에어컨 정지 쪽).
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

    # [하드 게이트] off 오버라이드 활성 → 즉시 정지. on/schedule보다 우선하는 최상위 안전 장치.
    if any(o.kind == "off" for o in active):
        return ScheduleState(occupied=False, setpoint=None)

    # A 레이어 — on 오버라이드 or 스케줄 기반 occupied 판정
    on_active = any(o.kind == "on" for o in active)
    occupied = on_active or _occupied_from_schedule(schedule, local)

    # 비어있으면 setpoint 계산 자체가 무의미 → None으로 조기 반환.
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

        # effective_from 비교: naive이면 KST로 가정(저장소가 tz를 안 붙인 레거시 행 방어).
        from_dt = override.effective_from
        if from_dt.tzinfo is None:
            from_dt = from_dt.replace(tzinfo=_KST)
        if from_dt > local:
            continue  # 아직 시작 전

        # setpoint는 반드시 effective_until이 있어야 함 (무기한 온도 고정은 위험 → 무시).
        if override.kind == "setpoint" and override.effective_until is None:
            logger.error(
                "setpoint 오버라이드에 effective_until 없음 (id=%s): 무시합니다",
                override.id,
            )
            continue

        # effective_until 비교: 반개구간 [effective_from, effective_until) — 종료시각 당일은 만료.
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
    # 초·마이크로초 절삭: 스케줄은 분 단위라 [open, close) 경계 비교를 분에 맞춘다.
    local_time = local.time().replace(second=0, microsecond=0)

    # 1순위: special_days — 특정 날짜 지정이 정규 요일/공휴일 규칙을 덮어씀.
    for special in schedule.operating.special_days:
        if special.date == today_str:
            if special.kind == "closed":
                return False
            if special.kind == "custom":
                # custom인데 시간이 비면 판정 불가 → 안전하게 영업 없음 처리.
                if special.open is None or special.close is None:
                    logger.error(
                        "special_day custom에 open/close 누락 (date=%s): 영업 없음으로 처리",
                        today_str,
                    )
                    return False
                return _in_half_open(local_time, special.open, special.close)

    # 2순위: closed_on_holidays — 공휴일 휴무 설정 시 한국 공휴일이면 영업 외.
    if schedule.operating.closed_on_holidays:
        kr_holidays = holidays.country_holidays("KR", years=local.year)
        if local.date() in kr_holidays:
            return False

    # 3순위: operating.hours (요일별) — 다중 구간 전체 순회(브레이크타임 매장 대응)
    iso_day = local.isoweekday()  # 1=월~7=일
    for group in schedule.operating.hours:
        valid_days = [d for d in group.days if 1 <= d <= 7]  # 범위 밖 요일코드 방어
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

    # 2순위: peaks (첫 매칭 승 — 구간 겹침 시 순서로 결정적 처리, 비결정성 제거)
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
        # "24:00"은 time()으로 표현 불가(0~23시) → 상한 무한대로 취급, open 이상이면 참.
        if close_string == "24:00":
            return time_value >= open_time
        close_time = _parse_hhmm(close_string)
        return open_time <= time_value < close_time
    except (ValueError, AttributeError):
        # 잘못된 시각 문자열은 크래시 대신 '구간 미포함'으로 흡수(안전 강하 원칙).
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

    # 만료 fallback: "24:00"/종료임박/휴무를 모두 익일 00:00 KST 한 지점으로 수렴시킴.
    def midnight_today() -> datetime:
        next_day = local.date() + timedelta(days=1)
        return datetime(next_day.year, next_day.month, next_day.day, 0, 0, tzinfo=_KST)

    # special_days 먼저 — occupied 판정과 동일한 우선순위(특정일이 정규 규칙을 덮음).
    for special in schedule.operating.special_days:
        if special.date == today_str:
            if special.kind == "closed":
                return midnight_today()
            if special.kind == "custom" and special.close:
                if special.close == "24:00":
                    return midnight_today()
                close_time = _parse_hhmm(special.close)
                # 아직 종료 전이면 그 종료시각, 이미 지났으면 자정으로.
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
                # now 이후에 끝나는 구간만 후보(이미 지난 종료는 무의미).
                if local_time < close_time:
                    candidates.append(
                        local.replace(
                            hour=close_time.hour,
                            minute=close_time.minute,
                            second=0,
                            microsecond=0,
                        )
                    )

    # 가장 가까운 종료가 다음 만료 → min. 후보 없으면 자정 fallback.
    if candidates:
        return min(candidates)

    return midnight_today()
