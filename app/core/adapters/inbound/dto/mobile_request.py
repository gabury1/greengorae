from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel


FeedbackType = Literal["hot", "cold", "pause"]


class FeedbackRequest(BaseModel):
    type: FeedbackType
    current_temp_c: Optional[float] = None
    current_humidity_percent: Optional[float] = None
    message: Optional[str] = None


class TemperatureRangeRequest(BaseModel):
    min_c: float
    max_c: float


class BusinessDayHoursRequest(BaseModel):
    open: Optional[str] = None
    close: Optional[str] = None


class WeeklyBusinessHoursRequest(BaseModel):
    mon: Optional[BusinessDayHoursRequest]
    tue: Optional[BusinessDayHoursRequest]
    wed: Optional[BusinessDayHoursRequest]
    thu: Optional[BusinessDayHoursRequest]
    fri: Optional[BusinessDayHoursRequest]
    sat: Optional[BusinessDayHoursRequest]
    sun: Optional[BusinessDayHoursRequest]


class BusinessHoursOverrideRequest(BaseModel):
    date: date
    closed: bool
    reason: Optional[str] = None
    open: Optional[str] = None
    close: Optional[str] = None


class BusinessHoursRequest(BaseModel):
    weekly: WeeklyBusinessHoursRequest
    overrides: list[BusinessHoursOverrideRequest] = []
