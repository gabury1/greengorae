from typing import Generic, Literal, Optional, TypeVar

from pydantic import BaseModel


DataT = TypeVar("DataT")


class SuccessResponse(BaseModel, Generic[DataT]):
    status: Literal[200] = 200
    data: DataT
    message: None = None


class DashboardMetricResponse(BaseModel):
    temperature_c: Optional[float] = None
    humidity_percent: Optional[float] = None
    measured_at: Optional[str] = None


class DashboardDeviceSummaryResponse(BaseModel):
    online_hub_count: int
    total_hub_count: int
    online_node_count: int
    total_node_count: int


class DashboardStoreSummaryResponse(BaseModel):
    id: str
    name: str
    region: str
    status: str
    latest_metric: Optional[DashboardMetricResponse] = None
    devices: DashboardDeviceSummaryResponse
    today_command_count: int
    alert_count: int


class DashboardStoreListsResponse(BaseModel):
    items: list[DashboardStoreSummaryResponse]


class DashboardAirconResponse(BaseModel):
    id: str
    name: str
    brand: str
    protocol: str
    status: str
    install_location: Optional[str] = None


class DashboardHubResponse(BaseModel):
    id: str
    name: str
    status: str
    firmware_version: str
    last_seen_at: Optional[str] = None


class DashboardNodeResponse(BaseModel):
    id: str
    aircon_id: str
    hub_id: str
    name: Optional[str] = None
    node_type: str
    status: str
    firmware_version: str
    last_seen_at: Optional[str] = None


class DashboardPolicySummaryResponse(BaseModel):
    id: str
    mode: str
    status: str
    min_target_temp: float
    max_target_temp: float
    default_target_temp: float


class DashboardStoreDetailResponse(BaseModel):
    id: str
    name: str
    address: str
    region: str
    store_type: str
    status: str
    latest_metric: Optional[DashboardMetricResponse] = None
    aircons: list[DashboardAirconResponse] = []
    hubs: list[DashboardHubResponse] = []
    nodes: list[DashboardNodeResponse] = []
    control_policy: Optional[DashboardPolicySummaryResponse] = None


class SensorReadingLogResponse(BaseModel):
    id: str
    node_id: str
    temperature_c: float
    humidity_percent: Optional[float] = None
    measured_at: str
    extra: Optional[dict] = None


class SensorReadingLogsResponse(BaseModel):
    items: list[SensorReadingLogResponse]
    next_cursor: Optional[str] = None


class CommandLogResponse(BaseModel):
    id: str
    command_type: str
    source: str
    status: str
    aircon_id: Optional[str] = None
    node_id: Optional[str] = None
    hub_id: Optional[str] = None
    payload: dict
    sent_at: Optional[str] = None
    acked_at: Optional[str] = None
    failure_reason: Optional[str] = None
    created_at: str


class CommandLogsResponse(BaseModel):
    items: list[CommandLogResponse]
    next_cursor: Optional[str] = None


class ManualControlResponse(BaseModel):
    control_request_id: str
    command_id: str
    status: str


class SavingsEstimateResponse(BaseModel):
    period: str
    estimated_kwh: Optional[float] = None
    avoided_runtime_min: Optional[int] = None
    assumed_power_kw: Optional[float] = None
    ac_count: int
    confidence: str
    method: str
    basis: str
    is_metered: bool
