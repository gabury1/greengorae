# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Adapters · Inbound(driving) — 응답 DTO(경계 계약)   [폴더: adapters/inbound/dto]
# 왜 이 레이어인가: HTTP 응답 body의 wire 형태(shape)를 Pydantic BaseModel로 '정의'한다.
#   도메인 엔티티(Aircon 등)를 바깥으로 내보낼 때 노출할 필드만 골라 고정하는 번역 계약이며,
#   비즈니스 규칙·조율·I/O가 전혀 없다. 안(application)이 만든 결과를 바깥(HTTP 클라이언트)이
#   읽을 형태로 매핑하는 '나가는 문의 서식지'이므로 inbound 어댑터에 속한다.
# 의존 규칙: 어댑터는 안쪽만 참조 가능(adapters→application→domain). 프레임워크(pydantic) 의존은
#   경계 바깥 계층이라 허용. domain/application을 향할 순 있어도 그 반대(안→어댑터)는 금지.
# 경계 점검: ✅ import는 표준 라이브러리(datetime/decimal/typing/uuid)와 pydantic뿐 —
#   domain·application·outbound 어댑터를 import하지 않는다. 순수 데이터 형태 선언이라 의존 방향을
#   역류시키는 코드가 없다. (도메인 모델을 직접 재노출하지 않고 별도 DTO로 복제해 계약을 격리 — AirconResponse 참조)
# ═══════════════════════════════════════════════════════
"""대시보드/관리자 HTTP API의 응답 body 계약(DTO) 모음.

목적: 유스케이스가 반환한 도메인/조회 결과를 클라이언트로 내보낼 JSON 형태로 고정한다.
핵심책임: 노출 필드·타입·선택성(Optional)·중첩 구조를 Pydantic 모델로 선언하는 것뿐 —
    변환/조율/직렬화 실행은 여기서 하지 않고 라우터 계층의 success()/jsonable_encoder가 담당.
주요 협력자: 이 DTO들을 SuccessResponse[...] 로 감싸 반환하는 inbound 라우터,
    그리고 이 형태로 매핑되는 원천인 도메인 엔티티(Aircon, Store, Membership 등).
    외부 계약이라 fixture(wire snapshot)로 형태가 고정된다.
"""

from datetime import datetime
from decimal import Decimal
from typing import Any, Generic, Literal, Optional, TypeVar
from uuid import UUID

from pydantic import BaseModel


DataT = TypeVar("DataT")


# 성공 응답의 공통 봉투(envelope). Generic으로 어떤 data DTO든 감싸 status/message 형태를 통일.
class SuccessResponse(BaseModel, Generic[DataT]):
    status: Literal[200] = 200  # 리터럴 200으로 고정 — 성공 봉투임을 스키마 레벨에서 못박음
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
    rated_kw: Optional[Decimal] = None  # 전력량(kW)은 부동소수 오차 없이 Decimal로 계약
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
    # owner(단수)와 owners(복수)를 함께 노출 — 공동소유 전환기 하위호환용 이중 표기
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
    next_cursor: Optional[str] = None  # 커서 페이지네이션 — None이면 마지막 페이지


class CommandLogResponse(BaseModel):
    id: str
    command_type: str
    source: str
    status: str
    aircon_id: Optional[str] = None
    node_id: Optional[str] = None
    hub_id: Optional[str] = None
    payload: dict
    sent_at: Optional[str] = None  # 전송 전/미ACK 단계면 None (명령 수명주기의 미도달 상태 반영)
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
    confidence: str  # 추정 신뢰도 — 실측(is_metered) 여부·표본에 따라 달라짐
    method: str
    basis: str
    is_metered: bool  # True면 실측 기반, False면 가정치(assumed_*) 기반 추정


# ── 스케줄 / 오버라이드 응답 DTO ──────────────────────────────────────────


class OperatingHourGroupResponse(BaseModel):
    days: list[int]  # 요일 묶음(같은 영업시간대를 공유하는 요일들)
    open: str
    close: str


class SpecialDayResponse(BaseModel):
    date: str
    kind: str  # 특별일 종류(휴무/단축 등) — open/close 유무는 kind에 따라 달라져 Optional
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
    payload: Optional[dict[str, Any]] = None  # 오버라이드 종류별 자유 형태 파라미터
    effective_from: datetime
    effective_until: Optional[datetime] = None  # None이면 무기한(수동 해제 전까지) 유효
    status: str


class ZoneSummaryResponse(BaseModel):
    name: str
    temp: float


class ControlStatusResponse(BaseModel):
    phase: str
    active_overrides: list[ControlOverrideResponse]  # 지금 적용 중
    scheduled_overrides: list[ControlOverrideResponse]  # 미래 예약분
    zones: list[ZoneSummaryResponse]
