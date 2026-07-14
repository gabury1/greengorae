from collections import Counter, defaultdict
from datetime import datetime
import re
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


def _parse_hhmm_minutes(s: str) -> int:
    """'HH:MM' 또는 '24:00' 를 분(0~1440)으로 파싱. 포맷·범위 오류 시 ValueError."""
    if s == "24:00":
        return 1440
    if not re.match(r"^\d{2}:\d{2}$", s):
        raise ValueError(f"시각 포맷 오류: {s!r} (HH:MM 또는 24:00 이어야 함)")
    hour, minute = int(s[:2]), int(s[3:])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"시각 범위 오류: {s!r} (00:00~23:59 또는 24:00)")
    return hour * 60 + minute


class OperatingHourGroup(BaseModel):
    days: list[int]  # 1=월~7=일 (ISO isoweekday)
    open: str  # "HH:MM"
    close: str  # "HH:MM" or "24:00"

    @model_validator(mode="after")
    def validate_times(self) -> "OperatingHourGroup":
        for d in self.days:
            if not (1 <= d <= 7):
                raise ValueError(
                    f"days 원소는 1~7(ISO isoweekday) 범위여야 합니다: {d}"
                )
        open_minutes = _parse_hhmm_minutes(self.open)
        close_minutes = _parse_hhmm_minutes(self.close)
        if open_minutes >= close_minutes:
            raise ValueError(
                f"open({self.open}) >= close({self.close}): 역전·동일 금지"
            )
        return self


class SpecialDay(BaseModel):
    date: str  # "YYYY-MM-DD"
    kind: Literal["closed", "custom"]
    open: str | None = None
    close: str | None = None
    label: str | None = None

    @model_validator(mode="after")
    def validate_custom_requires_times(self) -> "SpecialDay":
        if self.kind == "custom" and (self.open is None or self.close is None):
            raise ValueError("kind='custom'이면 open과 close가 모두 필요합니다")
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
            raise ValueError(
                f"start({self.start}) >= end({self.end}): 역전·동일 금지"
            )
        return self


class TemperatureSchedule(BaseModel):
    default_c: float = 24.0
    peaks: list[PeakPeriod] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_temperature_range(self) -> "TemperatureSchedule":
        if not (10.0 <= self.default_c <= 40.0):
            raise ValueError(
                f"default_c 범위 오류: {self.default_c} (허용: 10~40℃)"
            )
        for peak in self.peaks:
            if not (10.0 <= peak.target_c <= 40.0):
                raise ValueError(
                    f"peak.target_c 범위 오류: {peak.target_c} (허용: 10~40℃)"
                )
        return self

    @model_validator(mode="after")
    def validate_no_peak_overlap(self) -> "TemperatureSchedule":
        intervals = sorted(
            (_parse_hhmm_minutes(p.start), _parse_hhmm_minutes(p.end))
            for p in self.peaks
        )
        for i in range(len(intervals) - 1):
            if intervals[i][1] > intervals[i + 1][0]:
                raise ValueError(
                    f"피크 구간 겹침: {intervals[i]} vs {intervals[i + 1]}"
                )
        return self


class OperatingSchedule(BaseModel):
    hours: list[OperatingHourGroup] = Field(default_factory=list)
    special_days: list[SpecialDay] = Field(default_factory=list)
    closed_on_holidays: bool = False

    @model_validator(mode="after")
    def validate_no_special_day_duplicate(self) -> "OperatingSchedule":
        dates = [sd.date for sd in self.special_days]
        dupes = [d for d, cnt in Counter(dates).items() if cnt > 1]
        if dupes:
            raise ValueError(
                f"special_days에 중복된 날짜가 있습니다: {sorted(dupes)}"
            )
        return self

    @model_validator(mode="after")
    def validate_no_day_overlap(self) -> "OperatingSchedule":
        day_intervals: dict[int, list[tuple[int, int]]] = defaultdict(list)
        for group in self.hours:
            open_m = _parse_hhmm_minutes(group.open)
            close_m = _parse_hhmm_minutes(group.close)
            for day in group.days:
                if 1 <= day <= 7:
                    day_intervals[day].append((open_m, close_m))
        for day, intervals in day_intervals.items():
            intervals.sort()
            for i in range(len(intervals) - 1):
                if intervals[i][1] > intervals[i + 1][0]:
                    raise ValueError(
                        f"요일 {day}의 영업시간 구간 겹침: "
                        f"{intervals[i]} vs {intervals[i + 1]}"
                    )
        return self


class StoreSchedule(BaseModel):
    operating: OperatingSchedule = Field(default_factory=OperatingSchedule)
    temperature: TemperatureSchedule = Field(default_factory=TemperatureSchedule)


class ControlOverride(BaseModel):
    id: str
    store_id: str
    # NOTE(qp 삭제 작업, 커밋3): "probe"는 API 레벨(CreateOverrideRequest, dashboard_request.py)
    # 에서는 이미 거부되지만, 도메인 모델의 Literal 축소는 커밋5(qp 코드·테스트 삭제)로 미룬다.
    # test_auto_control_usecase.py(§6-1, 커밋5 삭제 대상)가 kind="probe" ControlOverride를
    # 직접 생성해 검증 중이라 여기서 먼저 좁히면 아직 살아있는 그 테스트가 깨진다.
    kind: Literal["off", "on", "setpoint", "probe"]
    payload: dict[str, Any] | None = None
    effective_from: datetime
    effective_until: datetime | None = None
    status: Literal["scheduled", "active", "done", "cancelled"]

    @model_validator(mode="after")
    def validate_override(self) -> "ControlOverride":
        if self.effective_from.tzinfo is None:
            raise ValueError("effective_from must be timezone-aware (naive datetime 금지)")
        if self.effective_until is not None and self.effective_until.tzinfo is None:
            raise ValueError("effective_until must be timezone-aware (naive datetime 금지)")
        if self.kind == "setpoint":
            if self.payload is None or self.payload.get("target_temp_c") is None:
                raise ValueError(
                    "setpoint override는 payload.target_temp_c가 필수입니다"
                )
        return self


class ScheduleState(BaseModel):
    occupied: bool
    setpoint: float | None  # occupied=False면 None도 허용(호출처가 무시)
