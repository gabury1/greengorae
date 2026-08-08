"""ports · View — 운영 대시보드의 **매장** 조회 투영.

매장 요약/상세와 거기 딸린 것들 — 최신 계측, 에어컨·허브·노드, 제어정책, 소유주 — 의
필드·타입·기본값만 규정한다. **전부 `StoreQueries` 한 포트가 만든다**(구현은
`postgres_store_queries`). 읽어서 응답으로 옮기는 쪽은 application usecase 이며 여기서는
그들을 알지 못한다. 계산·판정·I/O는 전혀 하지 않는다.

경계: **한 포트가 만드는 것만 여기 둔다.** 다른 포트가 만드는 투영은 그 포트를 따라
간다 — 센서 로그는 `telemetry.py`, 절감 추정 입력은 `insights.py`, 수동제어 대상은
`control.py` 다.

- 순수 투영이다. 도메인 불변식을 검사하지 않으며 validator를 두지 않는다.
- 결측이 정상이다: 신규 매장·센서 미연결·미ACK 명령 등에서 비는 필드는 Optional로 둔다.
- 시각은 이미 문자열로 직렬화된 상태로 담긴다(응답 표현에 가까운 투영이라서).
"""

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
