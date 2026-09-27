"""domain · Service — 매장이 그 날짜에 쉬는지 영업시간으로 판정한다."""

from datetime import date

from app.core.domain.models.store.values.business_hours import (
    WEEKDAY_KEYS,
    BusinessDayHours,
    BusinessHours,
    WeeklyBusinessHours,
)


class StoreBusinessHoursService:
    """영업시간 하나와 날짜 하나로 「그 매장이 그날 쉬는가」만 답한다."""

    def is_closed_on(self, business_hours: BusinessHours | None, on_date: date) -> bool:
        """그 날짜가 휴무인가.

        날짜 예외(`overrides`)가 요일(`weekly`)보다 먼저다. 영업시간이 없거나 일곱 요일이
        전부 비어 있으면 휴무가 아니라 설정하지 않은 것으로 본다 — 이 값으로 자동제어를
        멈추므로, 설정하지 않은 매장을 매일 쉬는 매장으로 읽으면 제어가 통째로 선다.

        Args:
            business_hours: 매장 영업시간. 설정하지 않았으면 `None` 이다.
            on_date: 판정할 날짜(매장 현지 날짜).
        Returns:
            쉬면 참, 영업하거나 판정할 값이 없으면 거짓.
        """
        if business_hours is None:
            return False
        on_date_iso = on_date.isoformat()
        for override in business_hours.overrides:
            if override.date == on_date_iso:
                return override.closed is True
        if all(self._day_hours(business_hours.weekly, key) is None for key in WEEKDAY_KEYS):
            return False
        return self._day_hours(business_hours.weekly, self._weekday_key(on_date)) is None

    @staticmethod
    def _weekday_key(on_date: date) -> str:
        """날짜의 요일을 `weekly` 키로 바꾼다 — `isoweekday()` 는 1(월)~7(일)이다."""
        return WEEKDAY_KEYS[on_date.isoweekday() - 1]

    @staticmethod
    def _day_hours(weekly: WeeklyBusinessHours, key: str) -> BusinessDayHours | None:
        """요일 키 하나의 영업 구간. 그날 휴무면 `None` 이다."""
        return getattr(weekly, key)
