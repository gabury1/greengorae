#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Model   [폴더: domain/models]
# 왜 이 레이어인가: 대시보드가 다루는 개념들(매장·기기·정책·명령로그·절감추정·수동제어)을
#   순수 pydantic 값객체로 '정의'만 한다. DB 조회도, HTTP 응답 직렬화도, 프레임워크 로직도 없고
#   그저 데이터 형태(shape)와 필드 계약을 고정한다. 어댑터(웹/DB)를 갈아끼워도 안 바뀌는
#   사업 개념의 핵이므로 도메인 모델이다.
# 의존 규칙: domain은 아무것도(포트·애플리케이션·어댑터·인프라) import 하지 않는다. 안쪽 최심부.
# 경계 점검: ✅ import는 typing.Optional과 pydantic.BaseModel뿐 — DB/HTTP/MQTT 등 인프라 의존 0.
#   pydantic은 검증·직렬화 라이브러리라 도메인 값객체 정의 용도로는 관례상 허용 범위(프레임워크 로직 아님).
#═══════════════════════════════════════════════════════
"""대시보드 화면이 소비하는 읽기전용 값객체(DTO) 모음.

목적: 운영 대시보드가 보여주는 개념 — 매장 요약/상세, 에어컨·허브·노드, 제어정책,
      명령 로그, 센서 로그, 절감량 추정, 수동제어 대상/결과 — 을 하나의 형태로 못박는다.
핵심책임: 필드·타입·기본값만 규정. 계산·판정·I/O는 전혀 하지 않는다(순수 데이터).
주요 협력자: 없음(도메인 최심부). 이 모델들을 채우는 쪽은 바깥의 애플리케이션/어댑터이며,
      여기서는 그들을 import하거나 알지 못한다 — 의존 방향은 항상 바깥→안이다.
"""
from typing import Optional

from pydantic import BaseModel


class DashboardMetric(BaseModel):
    # 측정값이 아직 없을 수 있어(신규 매장·센서 미연결) 전 필드 Optional.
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
    # owner(단수)는 레거시 단일 소유주, owners(복수)는 다중 소유주 지원 — 둘 다 유지해 하위호환.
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
    # 실계량 여부: True면 실측 전력, False면 정격기반 추정 — 신뢰도 해석의 분기점.
    is_metered: bool


class DashboardManualControlTarget(BaseModel):
    # 수동제어 1건을 실제로 쏘려면 4종 식별자가 다 필요하다: DB 기록용 UUID 2개 +
    # 물리 라우팅용 MAC 2개. UUID와 MAC을 섞지 말 것 — 용도가 다르다.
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
