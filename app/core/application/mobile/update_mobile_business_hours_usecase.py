import logging
import re
from datetime import date
from typing import Any

from app.common.error import AppException, MobileErrorCode
from app.core.application.auth.current_session import CurrentSession
from app.core.ports.repository import SensorRepository

logger = logging.getLogger(__name__)


WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
TIME_PATTERN = re.compile(r"^(?P<hour>[0-9]{2}):(?P<minute>[0-9]{2})$")


class UpdateMobileBusinessHoursUsecase:
    def __init__(self, repo: SensorRepository):
        self.repo = repo

    def execute(self, session: CurrentSession, request) -> dict:
        normalized = {
            "weekly": self._normalize_weekly(request.weekly),
            "overrides": self._normalize_overrides(request.overrides),
        }

        updated_business_hours = self.repo.update_mobile_business_hours(
            store_id=session.store_id,
            business_hours=normalized,
        )
        if updated_business_hours is None:
            raise AppException(MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND)
        logger.info(
            "모바일 영업시간 변경",
            extra={"_obs": {
                "event": "mobile_business_hours_updated",
                "log_group": "audit",
                "payload": {
                    "member_id": str(session.member_id),
                    "store_id": str(session.store_id),
                },
            }},
        )
        return updated_business_hours

    def _normalize_weekly(self, weekly: Any) -> dict:
        weekly_data = self._model_to_dict(weekly)
        if set(weekly_data.keys()) != set(WEEKDAYS):
            self._raise_invalid()

        return {
            day: self._normalize_day(weekly_data[day])
            for day in WEEKDAYS
        }

    def _normalize_overrides(self, overrides: list[Any]) -> list[dict]:
        normalized = []
        seen_dates = set()
        for override in overrides:
            override_data = self._model_to_dict(override)
            override_date = override_data.get("date")
            date_key = override_date.isoformat() if isinstance(override_date, date) else str(override_date)
            if date_key in seen_dates:
                self._raise_invalid()
            seen_dates.add(date_key)

            closed = override_data.get("closed")
            if closed is True:
                if override_data.get("open") is not None or override_data.get("close") is not None:
                    self._raise_invalid()
                item = {"date": date_key, "closed": True}
                if override_data.get("reason") is not None:
                    item["reason"] = override_data["reason"]
            else:
                day = self._normalize_day(
                    {"open": override_data.get("open"), "close": override_data.get("close")}
                )
                item = {"date": date_key, **day}
                if closed is not None:
                    item["closed"] = closed
                if override_data.get("reason") is not None:
                    item["reason"] = override_data["reason"]
            normalized.append(item)

        return sorted(normalized, key=lambda item: item["date"])

    def _normalize_day(self, day: Any) -> dict | None:
        if day is None:
            return None

        day_data = self._model_to_dict(day)
        open_time = day_data.get("open")
        close_time = day_data.get("close")
        if open_time is None and close_time is None:
            return None
        if open_time is None or close_time is None:
            self._raise_invalid()

        open_minutes = self._parse_open_time(open_time)
        close_minutes = self._parse_close_time(close_time)
        if open_minutes >= close_minutes:
            self._raise_invalid()
        return {"open": open_time, "close": close_time}

    def _parse_open_time(self, value: str) -> int:
        minutes = self._parse_time(value, allow_24=False)
        return minutes

    def _parse_close_time(self, value: str) -> int:
        return self._parse_time(value, allow_24=True)

    def _parse_time(self, value: str, *, allow_24: bool) -> int:
        match = TIME_PATTERN.match(value)
        if match is None:
            self._raise_invalid()
        hour = int(match.group("hour"))
        minute = int(match.group("minute"))
        if minute > 59:
            self._raise_invalid()
        if hour == 24:
            if not allow_24 or minute != 0:
                self._raise_invalid()
            return 24 * 60
        if hour > 23:
            self._raise_invalid()
        return hour * 60 + minute

    def _model_to_dict(self, value: Any) -> dict:
        if hasattr(value, "model_dump"):
            return value.model_dump()
        return dict(value)

    def _raise_invalid(self) -> None:
        raise AppException(MobileErrorCode.INVALID_MOBILE_BUSINESS_HOURS)
