"""매장 영업시간 값객체(`BusinessHours`)가 생성 시점에 거절하는 것들의 단위 테스트."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from app.core.domain.models.store.values.business_hours import BusinessHours

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _weekly(**days: Any) -> dict[str, Any]:
    """평일 09:00~18:00 · 일요일 휴무를 바탕으로 넘긴 요일만 바꾼다."""
    base: dict[str, Any] = {day: {"open": "09:00", "close": "18:00"} for day in WEEKDAYS}
    base["sun"] = None
    base.update(days)
    return base


def _hours(
    weekly: dict[str, Any] | None = None, overrides: list[dict[str, Any]] | None = None
) -> BusinessHours:
    return BusinessHours.model_validate(
        {"weekly": weekly if weekly is not None else _weekly(), "overrides": overrides or []}
    )


# --- 정상 ---------------------------------------------------------------


def test_accepts_app_notation_as_is() -> None:
    """앱이 보내는 표기 그대로 담긴다 — 쉬는 요일은 None, 자정 마감은 24:00."""
    hours = _hours(
        weekly=_weekly(fri={"open": "11:00", "close": "24:00"}),
        overrides=[
            {"date": "2026-10-03", "closed": True, "reason": "개천절"},
            {"date": "2026-10-09", "open": "12:00", "close": "17:00"},
        ],
    )

    assert hours.weekly.mon is not None
    assert (hours.weekly.mon.open, hours.weekly.mon.close) == ("09:00", "18:00")
    assert hours.weekly.fri is not None
    assert hours.weekly.fri.close == "24:00"
    assert hours.weekly.sun is None
    assert [o.date for o in hours.overrides] == ["2026-10-03", "2026-10-09"]
    assert hours.overrides[0].closed is True
    assert hours.overrides[0].reason == "개천절"
    assert (hours.overrides[1].open, hours.overrides[1].close) == ("12:00", "17:00")


def test_overrides_default_to_empty() -> None:
    hours = BusinessHours.model_validate({"weekly": _weekly()})

    assert hours.overrides == []


def test_overrides_are_held_in_date_order() -> None:
    """예외는 날짜순으로 담긴다 — 앱이 보낸 순서와 무관하게 같은 값이 같은 모양이 된다."""
    hours = _hours(
        overrides=[
            {"date": "2026-10-09", "open": "12:00", "close": "17:00"},
            {"date": "2026-10-03", "closed": True},
        ]
    )
    reordered = _hours(
        overrides=[
            {"date": "2026-10-03", "closed": True},
            {"date": "2026-10-09", "open": "12:00", "close": "17:00"},
        ]
    )

    assert [o.date for o in hours.overrides] == ["2026-10-03", "2026-10-09"]
    assert hours == reordered


# --- 불변식 1 · 요일 일곱 키 --------------------------------------------------


@pytest.mark.parametrize(
    "weekly",
    [
        {k: v for k, v in _weekly().items() if k != "wed"},  # 누락
        {**{k: v for k, v in _weekly().items() if k != "thu"}, "thur": None},  # 오타
        {**_weekly(), "holiday": None},  # 여분
    ],
    ids=["missing", "typo", "extra"],
)
def test_weekly_requires_exactly_seven_weekday_keys(weekly: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _hours(weekly=weekly)


def test_weekly_key_present_with_null_value_is_a_closed_day() -> None:
    """키가 있고 값이 None 인 것은 누락이 아니라 그날 휴무다."""
    hours = _hours(weekly=_weekly(sat=None))

    assert hours.weekly.sat is None


# --- 불변식 2 · open·close 는 함께 --------------------------------------------


@pytest.mark.parametrize(
    "day",
    [
        {"open": "09:00"},
        {"close": "18:00"},
        {"open": "09:00", "close": None},
        {"open": None, "close": "18:00"},
    ],
)
def test_weekly_day_rejects_one_sided_time(day: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _hours(weekly=_weekly(tue=day))


def test_weekly_day_with_both_times_absent_is_a_closed_day() -> None:
    """두 시각이 다 비었으면 그날 휴무다 — 앱이 null 대신 이렇게 보내기도 한다."""
    hours = _hours(weekly=_weekly(tue={"open": None, "close": None}))

    assert hours.weekly.tue is None


@pytest.mark.parametrize(
    "override",
    [
        {"date": "2026-10-09", "open": "12:00"},
        {"date": "2026-10-09", "close": "17:00"},
    ],
)
def test_override_rejects_one_sided_time(override: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _hours(overrides=[override])


# --- 불변식 3 · open < close --------------------------------------------------


@pytest.mark.parametrize(
    ("open_", "close"),
    [("18:00", "09:00"), ("09:00", "09:00")],
    ids=["reversed", "equal"],
)
def test_weekly_day_requires_open_before_close(open_: str, close: str) -> None:
    with pytest.raises(ValidationError):
        _hours(weekly=_weekly(mon={"open": open_, "close": close}))


@pytest.mark.parametrize(
    ("open_", "close"),
    [("18:00", "09:00"), ("09:00", "09:00")],
    ids=["reversed", "equal"],
)
def test_override_requires_open_before_close(open_: str, close: str) -> None:
    with pytest.raises(ValidationError):
        _hours(overrides=[{"date": "2026-10-09", "open": open_, "close": close}])


# --- 불변식 4 · HH:MM 과 24:00 특례 -------------------------------------------


@pytest.mark.parametrize(
    "bad",
    ["9:00", "09:0", "0900", "09:60", "25:00", "24:30", "09:00\n", " 09:00", "", "아홉시"],
)
def test_rejects_malformed_time(bad: str) -> None:
    with pytest.raises(ValidationError):
        _hours(weekly=_weekly(mon={"open": bad, "close": "18:00"}))
    with pytest.raises(ValidationError):
        _hours(weekly=_weekly(mon={"open": "00:00", "close": bad}))


def test_close_accepts_end_of_day() -> None:
    hours = _hours(weekly=_weekly(mon={"open": "00:00", "close": "24:00"}))

    assert hours.weekly.mon is not None
    assert hours.weekly.mon.close == "24:00"


def test_open_rejects_end_of_day() -> None:
    """24:00 에 여는 영업은 없다 — 특례는 닫는 쪽에만 있다."""
    with pytest.raises(ValidationError):
        _hours(weekly=_weekly(mon={"open": "24:00", "close": "24:00"}))
    with pytest.raises(ValidationError):
        _hours(overrides=[{"date": "2026-10-09", "open": "24:00", "close": "24:00"}])


def test_override_close_accepts_end_of_day() -> None:
    hours = _hours(overrides=[{"date": "2026-12-31", "open": "18:00", "close": "24:00"}])

    assert hours.overrides[0].close == "24:00"


# --- 불변식 5 · override 날짜 중복 ----------------------------------------------


def test_overrides_reject_duplicate_dates() -> None:
    with pytest.raises(ValidationError):
        _hours(
            overrides=[
                {"date": "2026-10-03", "closed": True},
                {"date": "2026-10-03", "open": "12:00", "close": "17:00"},
            ]
        )


@pytest.mark.parametrize("bad_date", ["2026-10-3", "20261003", "2026-02-31", "2026/10/03", ""])
def test_override_rejects_malformed_date(bad_date: str) -> None:
    """날짜는 0채움 확장표기(YYYY-MM-DD)만 받는다 — 중복 판정이 문자열 비교라서다."""
    with pytest.raises(ValidationError):
        _hours(overrides=[{"date": bad_date, "closed": True}])


# --- 불변식 6 · closed 와 시각은 함께 올 수 없다 -----------------------------------


@pytest.mark.parametrize(
    "times",
    [
        {"open": "12:00", "close": "17:00"},
        {"open": "12:00"},
        {"close": "17:00"},
    ],
)
def test_closed_override_rejects_times(times: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        _hours(overrides=[{"date": "2026-10-03", "closed": True, **times}])


def test_closed_override_without_times_is_accepted() -> None:
    hours = _hours(overrides=[{"date": "2026-10-03", "closed": True}])

    assert hours.overrides[0].closed is True
    assert hours.overrides[0].open is None
    assert hours.overrides[0].close is None
