from datetime import datetime
from decimal import Decimal
from typing import Any, Generic, Literal, Optional, TypeVar
from uuid import UUID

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


class StoreInvitationResponse(BaseModel):
    store_id: UUID
    connection_key: str
    invite_role: str
    expires_at: datetime


class StoreCreatedResponse(BaseModel):
    id: str
    name: str
    owner_invitation: Optional[StoreInvitationResponse] = None


class StoreInvitationRevokedResponse(BaseModel):
    store_id: UUID
    invite_role: str
    revoked_count: int


class DashboardMembershipResponse(BaseModel):
    id: UUID
    member_id: UUID
    store_id: UUID
    store_name: str
    store_status: str
    store_role: str
    status: str
    created_at: datetime
    updated_at: datetime


class DashboardUserResponse(BaseModel):
    id: UUID
    email: Optional[str] = None
    name: str
    phone: Optional[str] = None
    oauth_provider: Optional[str] = None
    is_platform_admin: bool
    status: str
    withdrawn_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
    memberships: list[DashboardMembershipResponse] = []


class DashboardUserListsResponse(BaseModel):
    items: list[DashboardUserResponse]
    total: int


class DashboardOwnerTransferResponse(BaseModel):
    store_id: UUID
    owner: DashboardMembershipResponse
    previous_owner: Optional[DashboardMembershipResponse] = None


class DashboardAirconResponse(BaseModel):
    id: str
    name: str
    brand: str
    protocol: str
    status: str
    model: Optional[str] = None
    install_location: Optional[str] = None


class AirconResponse(BaseModel):
    """에어컨 생성/수정 응답 계약.

    도메인 Aircon과 필드가 같지만 별도 DTO로 둔다 — 도메인 모델에 내부 필드가
    추가돼도 API로 새지 않게 경계를 고정한다 (wire 계약: aircon-create.json fixture).
    UUID/Decimal/datetime은 success()의 jsonable_encoder가 기존과 동일하게 직렬화한다.
    """

    id: UUID
    store_id: UUID
    name: str
    brand: str
    protocol: str
    model: Optional[str] = None
    rated_kw: Optional[Decimal] = None
    install_location: Optional[str] = None
    status: str
    created_at: datetime
    updated_at: datetime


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


class DashboardStoreOwnerResponse(BaseModel):
    member_id: str
    name: str
    email: Optional[str] = None
    phone: Optional[str] = None


class DashboardStoreDetailResponse(BaseModel):
    id: str
    name: str
    address: str
    region: str
    store_type: str
    status: str
    owner: Optional[DashboardStoreOwnerResponse] = None
    owners: list[DashboardStoreOwnerResponse] = []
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


# ── 스케줄 / 오버라이드 응답 DTO ──────────────────────────────────────────

class OperatingHourGroupResponse(BaseModel):
    days: list[int]
    open: str
    close: str


class SpecialDayResponse(BaseModel):
    date: str
    kind: str
    open: Optional[str] = None
    close: Optional[str] = None
    label: Optional[str] = None


class PeakPeriodResponse(BaseModel):
    start: str
    end: str
    target_c: float


class TemperatureScheduleResponse(BaseModel):
    default_c: float
    peaks: list[PeakPeriodResponse]


class OperatingScheduleResponse(BaseModel):
    hours: list[OperatingHourGroupResponse]
    special_days: list[SpecialDayResponse]
    closed_on_holidays: bool


class StoreScheduleResponse(BaseModel):
    operating: OperatingScheduleResponse
    temperature: TemperatureScheduleResponse


class ControlOverrideResponse(BaseModel):
    id: str
    store_id: str
    kind: str
    payload: Optional[dict[str, Any]] = None
    effective_from: datetime
    effective_until: Optional[datetime] = None
    status: str


class ZoneSummaryResponse(BaseModel):
    name: str
    temp: float


class ControlStatusResponse(BaseModel):
    phase: str
    active_overrides: list[ControlOverrideResponse]
    scheduled_overrides: list[ControlOverrideResponse]
    zones: list[ZoneSummaryResponse]
