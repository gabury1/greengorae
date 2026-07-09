from typing import Optional

from pydantic import BaseModel


class DashboardMetric(BaseModel):
    temperature_c: Optional[float] = None
    humidity_percent: Optional[float] = None
    measured_at: Optional[str] = None


class DashboardDeviceSummary(BaseModel):
    online_hub_count: int
    total_hub_count: int
    online_node_count: int
    total_node_count: int


class DashboardStoreSummary(BaseModel):
    id: str
    name: str
    region: str
    status: str
    latest_metric: Optional[DashboardMetric] = None
    devices: DashboardDeviceSummary
    today_command_count: int = 0
    alert_count: int = 0


class DashboardAircon(BaseModel):
    id: str
    name: str
    brand: str
    protocol: str
    status: str
    model: Optional[str] = None
    install_location: Optional[str] = None


class DashboardHub(BaseModel):
    id: str
    name: str
    status: str
    firmware_version: str
    last_seen_at: Optional[str] = None


class DashboardNode(BaseModel):
    id: str
    aircon_id: str
    hub_id: str
    name: Optional[str] = None
    node_type: str
    status: str
    firmware_version: str
    last_seen_at: Optional[str] = None


class DashboardPolicySummary(BaseModel):
    id: str
    mode: str
    status: str
    min_target_temp: float
    max_target_temp: float
    default_target_temp: float


class DashboardStoreOwner(BaseModel):
    member_id: str
    name: str
    email: Optional[str] = None
    phone: Optional[str] = None


class DashboardStoreDetail(BaseModel):
    id: str
    name: str
    address: str
    region: str
    store_type: str
    status: str
    owner: Optional[DashboardStoreOwner] = None
    owners: list[DashboardStoreOwner] = []
    latest_metric: Optional[DashboardMetric] = None
    aircons: list[DashboardAircon] = []
    hubs: list[DashboardHub] = []
    nodes: list[DashboardNode] = []
    control_policy: Optional[DashboardPolicySummary] = None


class DashboardCommandLog(BaseModel):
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


class DashboardSensorReadingLog(BaseModel):
    id: str
    node_id: str
    temperature_c: float
    humidity_percent: Optional[float] = None
    measured_at: str
    extra: Optional[dict] = None


class DashboardSavingsCandidate(BaseModel):
    aircon_id: str
    decided_action: str
    avoided_runtime_min: Optional[int] = None
    rated_kw: Optional[float] = None


class DashboardSavingsEstimateInputs(BaseModel):
    active_ac_count: int
    candidates: list[DashboardSavingsCandidate] = []


class DashboardSavingsEstimate(BaseModel):
    period: str
    estimated_kwh: Optional[float] = None
    avoided_runtime_min: Optional[int] = None
    assumed_power_kw: Optional[float] = None
    ac_count: int
    confidence: str
    method: str
    basis: str
    is_metered: bool


class DashboardManualControlTarget(BaseModel):
    aircon_id: str
    hub_id: str          # FK용 UUID (device_commands 기록)
    ir_node_id: str      # FK용 UUID (device_commands 기록)
    hub_mac: str         # MQTT topic용 — 허브는 자기 MAC 토픽을 구독한다
    ir_node_mac: str     # BLE target용 — 허브가 MAC으로 노드를 찾는다


class DashboardManualControlRecords(BaseModel):
    control_request_id: str
    command_id: str


class DashboardManualControlResult(BaseModel):
    control_request_id: str
    command_id: str
    status: str
