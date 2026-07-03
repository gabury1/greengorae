from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


FeedbackType = Literal["hot", "cold", "pause"]


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: FeedbackType


class TemperatureRangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_c: float
    max_c: float


class BusinessDayHoursRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    open: Optional[str] = None
    close: Optional[str] = None


class WeeklyBusinessHoursRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mon: Optional[BusinessDayHoursRequest]
    tue: Optional[BusinessDayHoursRequest]
    wed: Optional[BusinessDayHoursRequest]
    thu: Optional[BusinessDayHoursRequest]
    fri: Optional[BusinessDayHoursRequest]
    sat: Optional[BusinessDayHoursRequest]
    sun: Optional[BusinessDayHoursRequest]


class BusinessHoursOverrideRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: date
    closed: Optional[bool] = None
    reason: Optional[str] = None
    open: Optional[str] = None
    close: Optional[str] = None


class BusinessHoursRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    weekly: WeeklyBusinessHoursRequest
    overrides: list[BusinessHoursOverrideRequest] = Field(default_factory=list)
