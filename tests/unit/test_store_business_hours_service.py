"""매장 휴무 판정(`StoreBusinessHoursService.is_closed_on`)의 단위 테스트."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest

from app.core.domain.models.store.values.business_hours import WEEKDAY_KEYS, BusinessHours
from app.core.domain.services.store_business_hours_service import StoreBusinessHoursService

# 2026-10-04 는 일요일, 2026-10-05 는 월요일이다.
SUNDAY = date(2026, 10, 4)
MONDAY = date(2026, 10, 5)


def _weekly(**days: Any) -> dict[str, Any]:
    """월~토 09:00~18:00 · 일요일 휴무를 바탕으로 넘긴 요일만 바꾼다."""
    base: dict[str, Any] = {day: {"open": "09:00", "close": "18:00"} for day in WEEKDAY_KEYS}
    base["sun"] = None
    base.update(days)
    return base


def _hours(
    weekly: dict[str, Any] | None = None, overrides: list[dict[str, Any]] | None = None
) -> BusinessHours:
    return BusinessHours.model_validate(
        {"weekly": weekly if weekly is not None else _weekly(), "overrides": overrides or []}
    )


@pytest.fixture
def service() -> StoreBusinessHoursService:
    return StoreBusinessHoursService()


def test_값이_없으면_휴무가_아니다(service: StoreBusinessHoursService) -> None:
    """영업시간을 설정하지 않은 매장은 어느 날짜든 제어를 멈추지 않는다."""
    assert service.is_closed_on(None, SUNDAY) is False
    assert service.is_closed_on(None, MONDAY) is False


def test_요일이_None이면_휴무다(service: StoreBusinessHoursService) -> None:
    assert service.is_closed_on(_hours(), SUNDAY) is True


def test_요일에_시각이_있으면_휴무가_아니다(service: StoreBusinessHoursService) -> None:
    assert service.is_closed_on(_hours(), MONDAY) is False


@pytest.mark.parametrize("offset", range(7))
def test_요일_매핑이_날짜의_요일과_맞는다(service: StoreBusinessHoursService, offset: int) -> None:
    """그 요일 하나만 쉬게 하면 그 날짜만 휴무다 — 월~일이 한 칸씩 어긋나지 않는다."""
    on_date = MONDAY + timedelta(days=offset)
    open_day = {"open": "09:00", "close": "18:00"}
    weekly = {day: open_day for day in WEEKDAY_KEYS}
    weekly[WEEKDAY_KEYS[offset]] = None
    hours = _hours(weekly=weekly)

    assert service.is_closed_on(hours, on_date) is True
    assert service.is_closed_on(hours, on_date + timedelta(days=1)) is False


def test_날짜_예외_closed가_영업_요일을_이긴다(service: StoreBusinessHoursService) -> None:
    """월요일은 영업일이지만 그날만 쉰다고 넣으면 휴무다."""
    hours = _hours(overrides=[{"date": MONDAY.isoformat(), "closed": True, "reason": "임시휴무"}])

    assert service.is_closed_on(hours, MONDAY) is True


def test_날짜_예외_영업이_휴무_요일을_이긴다(service: StoreBusinessHoursService) -> None:
    """일요일은 휴무 요일이지만 그날만 다른 시각에 연다고 넣으면 휴무가 아니다."""
    hours = _hours(overrides=[{"date": SUNDAY.isoformat(), "open": "12:00", "close": "17:00"}])

    assert service.is_closed_on(hours, SUNDAY) is False


def test_다른_날짜의_예외는_무관하다(service: StoreBusinessHoursService) -> None:
    hours = _hours(
        overrides=[
            {"date": "2026-10-03", "closed": True},
            {"date": "2026-10-09", "open": "12:00", "close": "17:00"},
        ]
    )

    assert service.is_closed_on(hours, MONDAY) is False
    assert service.is_closed_on(hours, SUNDAY) is True


def test_주_전체가_영업이면_매일_휴무가_아니다(service: StoreBusinessHoursService) -> None:
    hours = _hours(weekly=_weekly(sun={"open": "10:00", "close": "20:00"}))

    for offset in range(7):
        assert service.is_closed_on(hours, MONDAY + timedelta(days=offset)) is False


def test_주_전체가_None이면_설정_안_함으로_보고_휴무가_아니다(service: StoreBusinessHoursService) -> None:
    """일곱 요일이 전부 비면 매일 쉬는 매장이 아니라 아직 시각을 넣지 않은 매장이다."""
    hours = _hours(weekly={day: None for day in WEEKDAY_KEYS})

    for offset in range(7):
        assert service.is_closed_on(hours, MONDAY + timedelta(days=offset)) is False


def test_주_전체가_None이어도_날짜_예외_closed는_휴무다(service: StoreBusinessHoursService) -> None:
    hours = _hours(
        weekly={day: None for day in WEEKDAY_KEYS},
        overrides=[{"date": MONDAY.isoformat(), "closed": True}],
    )

    assert service.is_closed_on(hours, MONDAY) is True
