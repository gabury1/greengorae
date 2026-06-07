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


class PauseRequestSummaryResponse(BaseModel):
    feedback_id: str
    requested_at: str


class AutomationResponse(BaseModel):
    status: str
    label: str
    active_pause_request: Optional[PauseRequestSummaryResponse] = None


class SensorStatusResponse(BaseModel):
    temperature_c: Optional[float] = None
    humidity_percent: Optional[float] = None
    last_sensor_seen_at: Optional[str] = None


class HomeSummaryResponse(BaseModel):
    comfort_status: str
    alert_count: int
    last_successful_control_at: Optional[str] = None
    message: Optional[str] = None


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


class MobileHomeResponse(BaseModel):
    store: StoreSummaryResponse
    automation: AutomationResponse
    sensor_status: SensorStatusResponse
    summary: HomeSummaryResponse
    freshness: FreshnessResponse
    savings_estimate: SavingsEstimateResponse
    quick_alert: Optional[QuickAlertResponse] = None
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


class TemperatureRangeResponse(BaseModel):
    min_c: float
    max_c: float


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


class MobileSettingsResponse(BaseModel):
    temperature_range: TemperatureRangeResponse
    business_hours: BusinessHoursResponse


class TemperatureRangeUpdateResponse(BaseModel):
    temperature_range: TemperatureRangeResponse
    message: str


class BusinessHoursUpdateResponse(BaseModel):
    business_hours: BusinessHoursResponse
    message: str
