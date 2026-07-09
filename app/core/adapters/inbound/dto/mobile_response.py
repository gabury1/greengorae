from typing import Generic, Literal, Optional, TypeVar

from pydantic import BaseModel, Field


DataT = TypeVar("DataT")


class SuccessResponse(BaseModel, Generic[DataT]):
    status: Literal[200] = 200
    data: DataT
    message: None = None


class StoreSummaryResponse(BaseModel):
    id: str
    name: str


class AutomationResponse(BaseModel):
    status: str
    label: str
    pause_reflected_at: Optional[str] = None


class SensorStatusResponse(BaseModel):
    temperature_c: Optional[float] = None
    humidity_percent: Optional[float] = None
    last_sensor_seen_at: Optional[str] = None


class ComfortResponse(BaseModel):
    status: str
    message: Optional[str] = None


class ControlResponse(BaseModel):
    last_applied_at: Optional[str] = None


class FreshnessResponse(BaseModel):
    status: str
    last_sensor_seen_at: Optional[str] = None
    server_time: str
    message: Optional[str] = None


class SavingsEstimateResponse(BaseModel):
    period: str
    estimated_kwh: Optional[float] = None
    avoided_runtime_min: Optional[int] = None
    rated_power_kw: Optional[float] = None
    ac_count: int
    confidence: str
    method: str
    basis: str
    is_metered: bool


class QuickAlertResponse(BaseModel):
    level: str
    title: str
    message: str


class ZoneStatusResponse(BaseModel):
    """TG-193: 에어컨(zone)별 상태. co2_ppm은 v1 센서 미지원 — 항상 None."""

    id: str
    name: str
    temperature_c: Optional[float] = None
    humidity_percent: Optional[float] = None
    co2_ppm: Optional[int] = None
    comfort_status: str
    automation_status: str
    last_sensor_seen_at: Optional[str] = None


class MobileHomeResponse(BaseModel):
    store: StoreSummaryResponse
    automation: AutomationResponse
    sensor_status: SensorStatusResponse
    comfort: ComfortResponse
    control: ControlResponse
    freshness: FreshnessResponse
    savings_estimate: SavingsEstimateResponse
    quick_alert: Optional[QuickAlertResponse] = None
    zones: list[ZoneStatusResponse] = Field(default_factory=list)
    server_time: str


class FeedbackResponse(BaseModel):
    feedback_id: str
    created_at: str


class RecentEventDetailRowResponse(BaseModel):
    label: str
    value: str


class RecentEventResponse(BaseModel):
    id: str
    event_type: str
    created_at: str
    location: Optional[str] = None
    action: str
    status: str
    title: str
    body: Optional[str] = None
    detail_rows: list[RecentEventDetailRowResponse] = Field(default_factory=list)


class RecentEventsResponse(BaseModel):
    items: list[RecentEventResponse]
    next_cursor: Optional[str] = None


class BusinessDayHoursResponse(BaseModel):
    open: Optional[str] = None
    close: Optional[str] = None


class WeeklyBusinessHoursResponse(BaseModel):
    mon: Optional[BusinessDayHoursResponse]
    tue: Optional[BusinessDayHoursResponse]
    wed: Optional[BusinessDayHoursResponse]
    thu: Optional[BusinessDayHoursResponse]
    fri: Optional[BusinessDayHoursResponse]
    sat: Optional[BusinessDayHoursResponse]
    sun: Optional[BusinessDayHoursResponse]


class BusinessHoursOverrideResponse(BaseModel):
    date: str
    closed: Optional[bool] = None
    reason: Optional[str] = None
    open: Optional[str] = None
    close: Optional[str] = None


class BusinessHoursResponse(BaseModel):
    weekly: WeeklyBusinessHoursResponse
    overrides: list[BusinessHoursOverrideResponse] = Field(default_factory=list)


class TemperatureRangeResponse(BaseModel):
    min_c: float
    max_c: float


class MobileSettingsResponse(BaseModel):
    temperature_range: Optional[TemperatureRangeResponse] = None
    business_hours: Optional[BusinessHoursResponse] = None


class TemperatureRangeUpdateResponse(BaseModel):
    temperature_range: TemperatureRangeResponse
    message: str


class BusinessHoursUpdateResponse(BaseModel):
    business_hours: BusinessHoursResponse
    message: str
