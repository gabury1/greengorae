# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Adapters · Inbound(driving)   [폴더: adapters/inbound/dto]
# 왜 이 레이어인가: 모바일 앱으로 '나가는' HTTP 응답의 바깥쪽 표현(wire schema)을
#   Pydantic 모델로 정의한다. 도메인 개념이 아니라 API 계약(직렬화 형태·필드 노출)이라서,
#   외부 입출력을 번역하는 inbound 어댑터의 DTO 역할이다. 도메인 엔티티는 이 모양을
#   몰라야 하고, 라우터/유스케이스 결과가 이 shape로 매핑되어 클라이언트로 나간다.
# 의존 규칙: 어댑터는 안쪽(application·domain)을 참조해도 되지만, 반대로 도메인/포트가
#   이 DTO를 참조하면 안 된다(바깥이 안을 알되 안은 바깥을 모른다).
# 경계 점검: ✅ import가 typing·pydantic뿐 — application/domain/포트를 끌어오지 않는
#   순수 표현 계층 leaf DTO다. 프레임워크(pydantic) 의존은 어댑터 레이어에선 정상.
# ═══════════════════════════════════════════════════════
"""모바일 앱 API의 아웃바운드 응답 스키마(Pydantic DTO) 모음.

목적: FastAPI 라우터가 유스케이스 결과를 클라이언트로 직렬화할 때 쓰는 응답 계약을 한곳에 정의.
핵심책임: 홈 대시보드(MobileHomeResponse)·존별 상태·최근 이벤트·영업시간/온도 설정·절감 추정 등
    각 엔드포인트가 내보내는 필드 형태와 옵셔널/기본값을 고정한다.
주요 협력자: inbound 라우터(이 DTO로 응답을 감싼다)와 SuccessResponse[Generic] 래퍼.
    도메인 모델이나 포트는 여기 등장하지 않는다 — 순전히 바깥 표현.
"""

from typing import Generic, Literal, Optional, TypeVar

from pydantic import BaseModel, Field


DataT = TypeVar("DataT")


# 성공 응답 공통 봉투: status=200 고정, data만 제네릭으로 갈아끼워 재사용.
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
    # is_metered: 실측 계량 여부. False면 추정치임을 클라이언트가 구분해 표기하도록 노출.
    is_metered: bool


class QuickAlertResponse(BaseModel):
    level: str
    title: str
    message: str


class ZoneStatusResponse(BaseModel):
    # co2_ppm은 필드로 계약엔 존재하되 v1 센서가 미지원 → 항상 None. 필드를 남겨둔 이유는
    # 클라이언트 스키마 안정성(추후 센서 지원 시 서버만 채우면 됨).
    """TG-193: 에어컨(zone)별 상태. co2_ppm은 v1 센서 미지원 — 항상 None."""

    id: str
    name: str
    temperature_c: Optional[float] = None
    humidity_percent: Optional[float] = None
    co2_ppm: Optional[int] = None
    comfort_status: str
    automation_status: str
    last_sensor_seen_at: Optional[str] = None


# 홈 화면 한 방(single-shot) 집계 응답: 여러 하위 DTO를 조립해 한 번에 내려준다.
class MobileHomeResponse(BaseModel):
    store: StoreSummaryResponse
    automation: AutomationResponse
    sensor_status: SensorStatusResponse
    comfort: ComfortResponse
    control: ControlResponse
    freshness: FreshnessResponse
    savings_estimate: SavingsEstimateResponse
    quick_alert: Optional[QuickAlertResponse] = None
    # zones/detail_rows류는 default_factory=list — 응답에 항상 배열 키가 존재하도록(누락 대신 빈 배열).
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
    # next_cursor: 커서 기반 페이지네이션. None이면 더 이상 페이지 없음.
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
    # 특정 날짜 예외(임시휴무/시간변경). closed=True면 open/close는 의미 없음.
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


# 설정 변경(update) 응답: 갱신 결과 + 사용자 노출용 message를 함께 담아 즉시 확인시킴.
class TemperatureRangeUpdateResponse(BaseModel):
    temperature_range: TemperatureRangeResponse
    message: str


class BusinessHoursUpdateResponse(BaseModel):
    business_hours: BusinessHoursResponse
    message: str
