"""ports · View — 운영 대시보드가 읽는 조회 투영 모음.

대시보드가 보여주는 개념 — 매장 요약/상세, 에어컨·허브·노드, 제어정책, 명령 로그,
센서 로그, 절감량 추정 입력, 수동제어 대상/기록 — 의 필드·타입·기본값만 규정한다.
채우는 쪽은 outbound 어댑터, 읽어서 응답으로 옮기는 쪽은 application usecase이며
여기서는 그들을 알지 못한다. 계산·판정·I/O는 전혀 하지 않는다.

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


class CommandLogView(BaseModel):
    id: str
    command_type: str
    source: str
    status: str
    # 명령 대상은 셋 중 무엇으로도 걸릴 수 있어(에어컨/노드/허브 단위) 각각 Optional.
    aircon_id: Optional[str] = None
    node_id: Optional[str] = None
    hub_id: Optional[str] = None
    payload: dict
    # 발송 전/미ACK/실패 단계에선 해당 타임스탬프·사유가 비어 있으므로 Optional.
    sent_at: Optional[str] = None
    acked_at: Optional[str] = None
    failure_reason: Optional[str] = None
    created_at: str


class SensorReadingLogView(BaseModel):
    id: str
    node_id: str
    temperature_c: float
    humidity_percent: Optional[float] = None
    measured_at: str
    extra: Optional[dict] = None


class SavingsCandidateView(BaseModel):
    aircon_id: str
    decided_action: str
    avoided_runtime_min: Optional[int] = None
    rated_kw: Optional[float] = None


class SavingsEstimateInputsView(BaseModel):
    active_ac_count: int
    candidates: list[SavingsCandidateView] = []


class ManualControlTargetView(BaseModel):
    """에어컨 하나로 명령을 보내는 경로 — **쏠 수 있는지는 판정하지 않는다.**

    NOTICE 상태 필드를 실어 나르되 그 값이 쓸 만한지는 안 본다. "어느 상태면 보낼 수 있나"는
    업무 판단이라 응용층이 진다(2026-08-04). 전에는 조회가 `WHERE` 로 다 걸러서, 못 쏘는
    이유 여섯 가지가 하나의 `None` 으로 뭉개졌다 — 부르는 쪽은 "에어컨이 없다"밖에 못 말했다.

    노드가 여럿이면 조회가 하나를 고른다(ONLINE 우선 → 오래된 것). 그건 행 선택이라 SQL 몫이다.
    """

    # 수동제어 1건을 실제로 쏘려면 4종 식별자가 다 필요하다: DB 기록용 UUID 2개 +
    # 물리 라우팅용 MAC 2개. UUID와 MAC을 섞지 말 것 — 용도가 다르다.
    aircon_id: str
    aircon_status: str  # ACTIVE 가 아니면 철거·교체된 에어컨이다
    # 아래 넷은 **IR 노드가 아직 안 붙었으면 전부 None** 이다. 노드 없이 에어컨만 등록된
    # 상태가 실재한다(2026-08-03 실측: 본죽&비빔밥 안양성원점 두 대).
    ir_node_id: Optional[str] = None  # FK용 UUID (device_commands 기록)
    ir_node_status: Optional[str] = None
    ir_node_mac: Optional[str] = None  # BLE target용 — 허브가 MAC으로 노드를 찾는다
    hub_id: Optional[str] = None  # FK용 UUID (device_commands 기록)
    hub_status: Optional[str] = None
    hub_mac: Optional[str] = None  # MQTT topic용 — 허브는 자기 MAC 토픽을 구독한다
