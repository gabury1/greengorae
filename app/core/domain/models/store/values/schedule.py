"""domain · Vo — 매장 스케줄(언제·몇 도로 운영하나)."""

from collections import Counter, defaultdict
from datetime import date as date_type
import re
from typing import Literal

from pydantic import BaseModel, Field, model_validator


def _parse_hhmm_minutes(s: str) -> int:
    """'HH:MM' 또는 '24:00' 를 분(0~1440)으로 파싱. 포맷·범위 오류 시 ValueError."""
    # "24:00"은 자정 마감(=1440분)을 표현하는 특례. 정규식 HH 범위(00~23)로는
    # 못 잡으므로 별도 분기로 먼저 처리한다.
    if s == "24:00":
        return 1440
    if not re.match(r"^\d{2}:\d{2}$", s):
        raise ValueError(f"시각 포맷 오류: {s!r} (HH:MM 또는 24:00 이어야 함)")
    hour, minute = int(s[:2]), int(s[3:])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"시각 범위 오류: {s!r} (00:00~23:59 또는 24:00)")
    return hour * 60 + minute


def _parse_iso_date(s: str) -> date_type:
    """'YYYY-MM-DD'(0채움 확장표기)를 date로 파싱. 포맷·달력 오류 시 ValueError."""
    try:
        parsed = date_type.fromisoformat(s)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"날짜 포맷 오류: {s!r} (YYYY-MM-DD 이어야 함)") from exc
    # fromisoformat은 구분자 없는 기본표기('20260705')도 받는다. 소비처는 이 문자열을
    # date.isoformat() 결과와 == 로 맞추므로 확장표기만 허용해야 비교가 성립한다.
    # 이 문자열을 `date.isoformat()` 결과와 `==` 로 맞추던 판정 둘(영업 중인가 · 만료 시각
    # 계산)은 2026-08-25 에 그 도메인 서비스와 함께 걷혔다 — 호출부가 0이었다.
    #
    # NOTE **소비처가 0이라고 이 검증을 완화하지 마라.** 걷힌 둘 중 만료 시각 계산이 렌즈 J
    # 「증상 A」의 도달 가능한 500 을 만든 함수다. 스케줄 판정은 제어부와 함께 다시 세우기로
    # 했고, 그때 느슨한 표기가 이미 저장돼 있으면 그 500 이 되살아난 채로 돌아온다.
    if parsed.isoformat() != s:
        raise ValueError(f"날짜 포맷 오류: {s!r} (YYYY-MM-DD 이어야 함)")
    return parsed


class OperatingHourGroup(BaseModel):
    days: list[int]  # 1=월~7=일 (ISO isoweekday)
    open: str  # "HH:MM"
    close: str  # "HH:MM" or "24:00"

    @model_validator(mode="after")
    def validate_times(self) -> "OperatingHourGroup":
        for d in self.days:
            # ISO isoweekday 규약(1~7) 밖 요일은 스케줄 매칭을 조용히 깨뜨리므로 거부.
            if not (1 <= d <= 7):
                raise ValueError(f"days 원소는 1~7(ISO isoweekday) 범위여야 합니다: {d}")
        open_minutes = _parse_hhmm_minutes(self.open)
        close_minutes = _parse_hhmm_minutes(self.close)
        # 동일(>=)도 금지: 길이 0 구간은 영업시간으로 의미 없음 + 겹침 판정을 오염.
        if open_minutes >= close_minutes:
            raise ValueError(f"open({self.open}) >= close({self.close}): 역전·동일 금지")
        return self


class SpecialDay(BaseModel):
    date: str  # "YYYY-MM-DD"
    kind: Literal["closed", "custom"]
    open: str | None = None
    close: str | None = None
    label: str | None = None

    @model_validator(mode="after")
    def validate_date(self) -> "SpecialDay":
        _parse_iso_date(self.date)
        return self

    @model_validator(mode="after")
    def validate_custom_requires_times(self) -> "SpecialDay":
        # kind='custom'은 그날만의 별도 영업시간을 뜻하므로 open/close가 반드시 있어야
        # 의미가 성립. 'closed'는 휴무라 시각이 없어도 됨(그래서 조건에서 제외).
        if self.kind == "custom" and (self.open is None or self.close is None):
            raise ValueError("kind='custom'이면 open과 close가 모두 필요합니다")
        return self

    @model_validator(mode="after")
    def validate_times(self) -> "SpecialDay":
        # 형제 모델(OperatingHourGroup·PeakPeriod)과 같은 겹: 포맷 + 역전 금지.
        # open/close는 None 허용 필드라 있는 값만 검사한다.
        open_minutes = _parse_hhmm_minutes(self.open) if self.open is not None else None
        close_minutes = _parse_hhmm_minutes(self.close) if self.close is not None else None
        if open_minutes is not None and close_minutes is not None:
            # 동일(>=)도 금지: 길이 0 구간은 그날 영업시간으로 의미가 없음.
            if open_minutes >= close_minutes:
                raise ValueError(f"open({self.open}) >= close({self.close}): 역전·동일 금지")
        return self


class PeakPeriod(BaseModel):
    start: str
    end: str
    target_c: float

    @model_validator(mode="after")
    def validate_times(self) -> "PeakPeriod":
        start_minutes = _parse_hhmm_minutes(self.start)
        end_minutes = _parse_hhmm_minutes(self.end)
        if start_minutes >= end_minutes:
            raise ValueError(f"start({self.start}) >= end({self.end}): 역전·동일 금지")
        return self


class TemperatureSchedule(BaseModel):
    default_c: float = 24.0
    peaks: list[PeakPeriod] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_temperature_range(self) -> "TemperatureSchedule":
        # 10~40℃: 물리적으로 말이 되는 setpoint 안전 범위. 밖이면 오타/버그로 간주해 차단.
        if not (10.0 <= self.default_c <= 40.0):
            raise ValueError(f"default_c 범위 오류: {self.default_c} (허용: 10~40℃)")
        for peak in self.peaks:
            if not (10.0 <= peak.target_c <= 40.0):
                raise ValueError(f"peak.target_c 범위 오류: {peak.target_c} (허용: 10~40℃)")
        return self

    @model_validator(mode="after")
    def validate_no_peak_overlap(self) -> "TemperatureSchedule":
        # 시작분 기준 정렬 후 인접 구간만 비교하면 O(n log n)으로 겹침 전수 검출 가능.
        # 겹치는 피크가 있으면 "지금 어느 target_c냐"가 모호해지므로 원천 차단.
        intervals = sorted((_parse_hhmm_minutes(p.start), _parse_hhmm_minutes(p.end)) for p in self.peaks)
        for i in range(len(intervals) - 1):
            if intervals[i][1] > intervals[i + 1][0]:
                raise ValueError(f"피크 구간 겹침: {intervals[i]} vs {intervals[i + 1]}")
        return self


# NOTE 매장 영업시간의 정본이 아니다. 정본은 `BusinessHours`(`stores.business_hours`)이고
#   제어의 휴무 판정도 그쪽을 읽는다. 이 모델은 대시보드 운영정보 탭이 아직 읽고 쓰는 옛 칸
#   (`stores.schedule.operating`)이며, 둘을 잇는 코드는 없다 — 대시보드에서 바꾼 값은 제어에
#   닿지 않는다. 대시보드가 `BusinessHours` 로 옮겨간 뒤 이 칸과 함께 걷는다.
class OperatingSchedule(BaseModel):
    hours: list[OperatingHourGroup] = Field(default_factory=list)
    special_days: list[SpecialDay] = Field(default_factory=list)
    closed_on_holidays: bool = False

    @model_validator(mode="after")
    def validate_no_special_day_duplicate(self) -> "OperatingSchedule":
        # 같은 날짜에 특정일이 두 개면 어느 규칙이 이기는지 불명확 → 중복 자체를 금지.
        dates = [sd.date for sd in self.special_days]
        dupes = [d for d, cnt in Counter(dates).items() if cnt > 1]
        if dupes:
            raise ValueError(f"special_days에 중복된 날짜가 있습니다: {sorted(dupes)}")
        return self

    @model_validator(mode="after")
    def validate_no_day_overlap(self) -> "OperatingSchedule":
        # 요일별로 구간을 모은 뒤(한 그룹이 여러 요일에 걸치므로 day 단위로 재분해)
        # 각 요일 안에서만 정렬·인접비교로 겹침 검사. 서로 다른 요일끼리는 겹칠 수 없음.
        day_intervals: dict[int, list[tuple[int, int]]] = defaultdict(list)
        for group in self.hours:
            open_m = _parse_hhmm_minutes(group.open)
            close_m = _parse_hhmm_minutes(group.close)
            for day in group.days:
                # 여기서 1~7 재확인: 그룹 validator를 통과했어도 방어적으로 범위 밖은 무시.
                if 1 <= day <= 7:
                    day_intervals[day].append((open_m, close_m))
        for day, intervals in day_intervals.items():
            intervals.sort()
            for i in range(len(intervals) - 1):
                if intervals[i][1] > intervals[i + 1][0]:
                    raise ValueError(f"요일 {day}의 영업시간 구간 겹침: {intervals[i]} vs {intervals[i + 1]}")
        return self


class StoreSchedule(BaseModel):
    operating: OperatingSchedule = Field(default_factory=OperatingSchedule)
    temperature: TemperatureSchedule = Field(default_factory=TemperatureSchedule)
