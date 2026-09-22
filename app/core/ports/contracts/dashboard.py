"""ports · View — 운영 대시보드의 **매장** 조회 투영."""

from typing import Optional

from pydantic import BaseModel


class MetricView(BaseModel):
    # 측정값이 아직 없을 수 있어(신규 매장·센서 미연결) 전 필드 Optional.
    temperature_c: Optional[float] = None
    humidity_percent: Optional[float] = None
    measured_at: Optional[str] = None


class DeviceSummaryView(BaseModel):
    online_hub_count: int
    total_hub_count: int
    online_node_count: int
    total_node_count: int


class StoreSummaryView(BaseModel):
    id: str
    name: str
    region: str
    status: str
    latest_metric: Optional[MetricView] = None
    devices: DeviceSummaryView
    today_command_count: int = 0
    alert_count: int = 0


class AirconView(BaseModel):
    id: str
    name: str
    brand: str
    protocol: str
    status: str
    model: Optional[str] = None
    install_location: Optional[str] = None


class HubView(BaseModel):
    id: str
    name: str
    status: str
    firmware_version: str
    last_seen_at: Optional[str] = None


class NodeView(BaseModel):
    id: str
    aircon_id: str
    hub_id: str
    name: Optional[str] = None
    node_type: str
    status: str
    firmware_version: str
    last_seen_at: Optional[str] = None


class PolicySummaryView(BaseModel):
    id: str
    mode: str
    status: str
    min_target_temp: float
    max_target_temp: float
    default_target_temp: float


class StoreOwnerView(BaseModel):
    member_id: str
    name: str
    email: Optional[str] = None
    phone: Optional[str] = None


class StoreDetailView(BaseModel):
    id: str
    name: str
    address: str
    region: str
    store_type: str
    status: str
    # owner(단수)는 레거시 단일 소유주, owners(복수)는 다중 소유주 지원 — 둘 다 유지해 하위호환.
    owner: Optional[StoreOwnerView] = None
    owners: list[StoreOwnerView] = []
    latest_metric: Optional[MetricView] = None
    aircons: list[AirconView] = []
    hubs: list[HubView] = []
    nodes: list[NodeView] = []
    control_policy: Optional[PolicySummaryView] = None
