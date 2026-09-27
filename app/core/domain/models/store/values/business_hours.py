"""domain · Vo — 매장 영업시간(요일별 한 구간 + 날짜 예외)."""

from collections import Counter
from collections.abc import Mapping
from datetime import date as date_type
import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

WEEKDAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

END_OF_DAY = "24:00"
_MINUTES_PER_DAY = 24 * 60
# `\d` 는 유니코드 숫자까지 받으므로 ASCII 숫자로 못 박는다.
_HHMM = re.compile(r"[0-9]{2}:[0-9]{2}")


def _parse_hhmm_minutes(value: str, *, allow_end_of_day: bool) -> int:
    """'HH:MM' 을 분으로 판다. `allow_end_of_day` 면 '24:00'(=1440분)도 받는다."""
    # 자정 마감은 닫는 시각에만 뜻이 있다 — 하루 끝에 여는 영업은 없다.
    if value == END_OF_DAY:
        if not allow_end_of_day:
            raise ValueError(f"여는 시각에는 {END_OF_DAY} 를 쓸 수 없습니다")
        return _MINUTES_PER_DAY
    # fullmatch: `re.match(...$)` 는 끝의 줄바꿈 하나를 통과시킨다.
    if not _HHMM.fullmatch(value):
        raise ValueError(f"시각 포맷 오류: {value!r} (HH:MM 이어야 함)")
    hour, minute = int(value[:2]), int(value[3:])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"시각 범위 오류: {value!r} (00:00~23:59, 닫는 시각만 {END_OF_DAY})")
    return hour * 60 + minute


def _validate_span(open_: str, close: str) -> None:
    """한 구간의 두 시각을 재고 `open < close` 를 강제한다."""
    open_minutes = _parse_hhmm_minutes(open_, allow_end_of_day=False)
    close_minutes = _parse_hhmm_minutes(close, allow_end_of_day=True)
    # 동일(>=)도 금지: 길이 0 구간은 영업시간으로 뜻이 없다. 자정을 넘기는 영업은
    # close 의 24:00 으로만 표현한다.
    if open_minutes >= close_minutes:
        raise ValueError(f"open({open_}) >= close({close}): 역전·동일 금지")


def _parse_iso_date(value: str) -> date_type:
    """'YYYY-MM-DD'(0채움 확장표기)를 date 로 판다. 포맷·달력 오류 시 ValueError."""
    try:
        parsed = date_type.fromisoformat(value)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"날짜 포맷 오류: {value!r} (YYYY-MM-DD 이어야 함)") from exc
    # fromisoformat 은 기본표기('20261003')도 받는다. 날짜 중복을 문자열로 재므로
    # 표기가 하나여야 같은 날이 같은 문자열이 된다.
    if parsed.isoformat() != value:
        raise ValueError(f"날짜 포맷 오류: {value!r} (YYYY-MM-DD 이어야 함)")
    return parsed


class BusinessDayHours(BaseModel):
    """한 요일의 영업 구간 — 여는 시각과 닫는 시각이 둘 다 있다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    open: str  # "HH:MM"
    close: str  # "HH:MM". 자정 마감은 "24:00".

    @model_validator(mode="after")
    def validate_span(self) -> "BusinessDayHours":
        _validate_span(self.open, self.close)
        return self


class WeeklyBusinessHours(BaseModel):
    """요일별 영업시간. 일곱 키가 전부 있어야 하고, 값이 None 이면 그날 휴무다."""

    # 기본값이 없어 키 누락을, extra="forbid" 가 오타·여분 키를 거절한다.
    model_config = ConfigDict(frozen=True, extra="forbid")

    mon: BusinessDayHours | None
    tue: BusinessDayHours | None
    wed: BusinessDayHours | None
    thu: BusinessDayHours | None
    fri: BusinessDayHours | None
    sat: BusinessDayHours | None
    sun: BusinessDayHours | None

    @field_validator(*WEEKDAY_KEYS, mode="before")
    @classmethod
    def fold_empty_day(cls, value: Any) -> Any:
        # 두 시각이 다 비었으면 그날 휴무다 — 앱이 null 대신 {open: null, close: null} 을
        # 보내기도 한다. 한쪽만 비었으면 그대로 넘겨 BusinessDayHours 가 거절한다.
        if (
            isinstance(value, Mapping)
            and set(value) <= {"open", "close"}
            and value.get("open") is None
            and value.get("close") is None
        ):
            return None
        return value


class BusinessHoursOverride(BaseModel):
    """그날만 주간 영업시간을 덮어쓰는 예외 — 휴무(`closed`)거나 그날의 구간이다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    date: str  # "YYYY-MM-DD"
    closed: bool | None = None
    open: str | None = None
    close: str | None = None
    reason: str | None = None

    @model_validator(mode="after")
    def validate_override(self) -> "BusinessHoursOverride":
        _parse_iso_date(self.date)
        has_open, has_close = self.open is not None, self.close is not None
        # 휴무라면서 시각을 함께 주면 어느 쪽이 그날의 뜻인지 정할 수 없다.
        if self.closed is True and (has_open or has_close):
            raise ValueError(f"{self.date}: closed=True 면 open·close 를 함께 지정할 수 없습니다")
        if has_open != has_close:
            raise ValueError(f"{self.date}: open 과 close 는 둘 다 있거나 둘 다 없어야 합니다")
        if self.open is not None and self.close is not None:
            _validate_span(self.open, self.close)
        return self


class BusinessHours(BaseModel):
    """매장 영업시간의 정본 — 앱이 보내는 표기(`weekly` + `overrides`) 그대로다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    weekly: WeeklyBusinessHours
    overrides: list[BusinessHoursOverride] = Field(default_factory=list)

    @field_validator("overrides", mode="after")
    @classmethod
    def sort_overrides_by_date(cls, value: list[BusinessHoursOverride]) -> list[BusinessHoursOverride]:
        # 입력 순서에는 뜻이 없다 — 날짜순으로 세워야 같은 값이 같은 모양으로 저장·응답된다.
        # 날짜 표기가 'YYYY-MM-DD' 하나로 고정돼 있어 문자열 순서가 곧 날짜 순서다.
        return sorted(value, key=lambda override: override.date)

    @model_validator(mode="after")
    def validate_no_override_duplicate(self) -> "BusinessHours":
        # 같은 날짜에 예외가 둘이면 어느 쪽이 이기는지 정할 수 없다 — 중복 자체를 막는다.
        dupes = [d for d, cnt in Counter(o.date for o in self.overrides).items() if cnt > 1]
        if dupes:
            raise ValueError(f"overrides 에 중복된 날짜가 있습니다: {sorted(dupes)}")
        return self
