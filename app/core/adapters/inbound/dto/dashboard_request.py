#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Adapters · Inbound(driving)   [폴더: adapters/inbound/dto]
# 왜 이 레이어인가: HTTP 요청 본문(JSON)을 애플리케이션이 다룰 수 있는 타입 있는
#   커맨드 객체로 '번역'하는 입력 경계의 계약. Pydantic 검증(형식·범위·partial-update 규칙)으로
#   바깥→안으로 들어오는 페이로드를 정화한다. 유스케이스를 호출하지 않고 그 재료만 만든다.
# 의존 규칙: 어댑터는 안쪽(application·domain)만 바라본다. domain을 import해도 OK(바깥→안),
#   단 application/다른 어댑터/인프라를 끌어오면 안 된다.
# 경계 점검: ✅ import는 pydantic(프레임워크)과 domain.models.schedule(StoreSchedule)뿐.
#   도메인을 스키마 SoT로 재사용(line 8·111)하는 건 어댑터→도메인 정방향이라 규칙 준수.
#   유스케이스 참조 없음(주석에 언급된 ManageOverrideUsecase는 실제 import 아님, line 257).
#═══════════════════════════════════════════════════════
"""대시보드/설치/제어 인바운드 REST 요청 DTO 모음.

목적: FastAPI 라우터가 받는 JSON 본문을 Pydantic 모델로 파싱·검증해 유스케이스에 넘길
안전한 입력을 만든다. 핵심 책임은 (1) 형식·길이·범위 검증, (2) 문자열 정규화(trim/lower),
(3) PATCH류의 omitted vs explicit-null 구분(model_fields_set), (4) 로그 인젝션 방지용
제어문자 차단이다.

주요 협력자: pydantic(BaseModel/validator), 도메인 모델 StoreSchedule(스케줄 요청의
스키마 SoT로 그대로 재사용). 실제 사용처인 라우터·유스케이스는 이 파일이 알지 못한다
(입력 계약만 정의, 조율은 상위 레이어 몫).
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.domain.models.device import Aircon
from app.core.domain.models.schedule import StoreSchedule


class CreateStoreRequest(BaseModel):
    name: str
    store_type: str
    address: str = ""
    issue_owner_invitation: bool = False


class ManualControlRequest(BaseModel):
    aircon_id: str
    power: str
    target_temp_c: Optional[float] = None
    mode: Optional[str] = None
    fan: Optional[str] = None
    swing: Optional[str] = None


class CreateAirconRequest(BaseModel):
    name: str
    brand: str
    protocol: str
    rated_kw: Decimal = Field(gt=0)
    model: Optional[str] = None
    install_location: Optional[str] = None


class UpdateAirconRequest(BaseModel):
    # 4개 필드 모두 default=None + model_fields_set으로 omitted vs explicit-null을 구분한다.
    # (pydantic v2 표준: explicit None을 보내면 해당 키가 model_fields_set에 포함됨.)
    #
    # extra="forbid": 스키마에 없는 필드(예: rated_kw, protocol)가 섞여 들어오면 422로
    # 거부한다 — 스펠링 실수나 다른 리소스의 필드를 조용히 무시하지 않고 드러낸다. (codex Medium)
    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(default=None, max_length=100)
    brand: Optional[str] = Field(default=None, max_length=100)
    model: Optional[str] = Field(default=None, max_length=200)
    install_location: Optional[str] = Field(default=None, max_length=200)

    @field_validator("name", mode="before")
    @classmethod
    def _clean_name(cls, v: Any) -> Any:
        if isinstance(v, str):
            v = v.strip()
            if v == "":
                raise ValueError("name은 공백일 수 없습니다.")
            # 제어 문자 차단 — 409 conflict detail에 name이 그대로 echo되므로
            # 개행/제어문자를 허용하면 로그 인젝션 벡터가 된다. (codex High)
            if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in v):
                raise ValueError("name에 제어 문자를 사용할 수 없습니다.")
        return v

    @field_validator("brand", mode="before")
    @classmethod
    def _clean_brand(cls, v: Any) -> Any:
        if isinstance(v, str):
            v = v.strip()
            if v == "":
                raise ValueError("brand는 공백일 수 없습니다.")
        return v

    @field_validator("model", "install_location", mode="before")
    @classmethod
    def _clean_nullable(cls, v: Any) -> Any:
        # model/install_location은 clear 가능한 필드 — 공백만 있는 문자열은 "비우기 의도"로
        # 취급해 None으로 정규화한다 (FE가 trim() || null로 보내는 것과 BE 의미를 맞춘다).
        if isinstance(v, str):
            v = v.strip()
            if v == "":
                return None
        return v

    @model_validator(mode="after")
    def _validate_partial(self) -> "UpdateAirconRequest":
        # PATCH 세만틱: 아무 필드도 안 왔으면 no-op 요청이므로 거부.
        provided = self.model_fields_set
        if not provided:
            raise ValueError("수정할 필드가 최소 하나 있어야 합니다.")
        # name/brand는 값을 비울 수 없음 (null 금지). model/install_location만 clear 허용.
        # 비우기 금지 필드 목록은 도메인(Aircon.NON_CLEARABLE_FIELDS)이 단일 소유.
        # → explicit-null로 왔는지(provided에 포함 + 값 None)를 체크해 구분.
        for non_nullable in Aircon.NON_CLEARABLE_FIELDS:
            if non_nullable in provided and getattr(self, non_nullable) is None:
                raise ValueError(f"{non_nullable}은(는) 비울 수 없습니다.")
        return self


class PairNodeItem(BaseModel):
    node_type: str
    node_id: UUID


class PairNodesRequest(BaseModel):
    nodes: list[PairNodeItem]


class RegisterHubRequest(BaseModel):
    mac_address: str
    name: str


# ── 스케줄 / 오버라이드 요청 DTO ──────────────────────────────────────────

# 도메인 모델이 스키마 SoT이며 모든 검증 로직을 포함하므로 직접 사용
# (WHY: 어댑터→도메인 정방향 재사용. DTO를 따로 두면 도메인 규칙이 두 곳으로 갈려 표류함.)
StoreScheduleRequest = StoreSchedule


class CreateWorkOrderRequest(BaseModel):
    """설치 작업서 생성 — 설치기사는 자유텍스트(계정 아님), 장치는 허브/노드 id 목록."""

    installer_name: str = Field(min_length=1, max_length=100)
    installer_phone: Optional[str] = Field(default=None, max_length=32)
    scheduled_date: date
    note: Optional[str] = Field(default=None, max_length=500)
    # max_length=200: 한 작업서에 붙일 장치 수 상한 — 무제한 배열로 인한 페이로드 폭주 방지.
    hub_ids: list[UUID] = Field(default_factory=list, max_length=200)
    node_ids: list[UUID] = Field(default_factory=list, max_length=200)

    @field_validator("installer_name")
    @classmethod
    def strip_installer_name(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("installer_name은 공백일 수 없습니다")
        return stripped


DashboardUserStatus = Literal["active", "suspended"]
DashboardMembershipRole = Literal["owner", "manager", "staff", "viewer"]
DashboardMembershipStatus = Literal["active", "archived"]


def _strip_text(v: Any) -> Any:
    if isinstance(v, str):
        return v.strip()
    return v


def _normalize_email(v: Any) -> Any:
    # 최소 형식 검증 + 소문자 정규화. 완전한 RFC 파싱이 아니라 "@ 존재/양끝 아님" 수준의
    # 방어선 — 저장 전 일관성(대소문자 중복 계정 방지)과 명백한 오입력 차단이 목적.
    if isinstance(v, str):
        value = v.strip().lower()
        if not value or "@" not in value or value.startswith("@") or value.endswith("@"):
            raise ValueError("email 형식이 올바르지 않습니다")
        # 제어문자 차단: email이 에러 detail/로그에 echo되므로 로그 인젝션 벡터 방지.
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
            raise ValueError("email에 제어 문자를 사용할 수 없습니다")
        return value
    return v


class DashboardInitialMembershipRequest(BaseModel):
    store_id: UUID
    store_role: DashboardMembershipRole = "staff"


class CreateDashboardUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(max_length=320)
    name: str = Field(min_length=1, max_length=100)
    phone: Optional[str] = Field(default=None, max_length=32)
    is_platform_admin: bool = False
    membership: Optional[DashboardInitialMembershipRequest] = None

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, v: Any) -> Any:
        return _normalize_email(v)

    @field_validator("name", "phone", mode="before")
    @classmethod
    def strip_strings(cls, v: Any) -> Any:
        # 빈 문자열은 None으로 접어 넣어 "미입력"과 동일 취급.
        stripped = _strip_text(v)
        if stripped == "":
            return None
        return stripped

    @model_validator(mode="after")
    def validate_name(self) -> "CreateDashboardUserRequest":
        # strip 후 None이 된 name(공백만 입력)을 최종 방어 — min_length는 strip 전 값 기준이라
        # 여기서 한 번 더 걸러야 공백 이름을 확실히 막는다.
        if not self.name:
            raise ValueError("name은 공백일 수 없습니다")
        return self


class UpdateDashboardUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Optional[str] = Field(default=None, max_length=320)
    name: Optional[str] = Field(default=None, max_length=100)
    phone: Optional[str] = Field(default=None, max_length=32)
    is_platform_admin: Optional[bool] = None
    status: Optional[DashboardUserStatus] = None

    @field_validator("email", mode="before")
    @classmethod
    def normalize_optional_email(cls, v: Any) -> Any:
        # PATCH: None(미입력)은 그대로 통과, 값이 있으면 정규화·검증.
        if v is None:
            return None
        return _normalize_email(v)

    @field_validator("name", "phone", mode="before")
    @classmethod
    def strip_optional_strings(cls, v: Any) -> Any:
        stripped = _strip_text(v)
        if stripped == "":
            return None
        return stripped

    @model_validator(mode="after")
    def validate_partial(self) -> "UpdateDashboardUserRequest":
        # PATCH 세만틱 + non-nullable 필드 clear 금지 (phone은 목록에서 빠져 clear 허용).
        if not self.model_fields_set:
            raise ValueError("수정할 필드가 최소 하나 있어야 합니다")
        for field in ("email", "name", "is_platform_admin", "status"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field}은(는) 비울 수 없습니다")
        return self


class CreateDashboardMembershipRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    store_id: UUID
    store_role: DashboardMembershipRole = "staff"


class UpdateDashboardMembershipRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    store_role: Optional[DashboardMembershipRole] = None
    status: Optional[DashboardMembershipStatus] = None

    @model_validator(mode="after")
    def validate_partial(self) -> "UpdateDashboardMembershipRequest":
        if not self.model_fields_set:
            raise ValueError("수정할 필드가 최소 하나 있어야 합니다")
        for field in ("store_role", "status"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field}은(는) 비울 수 없습니다")
        return self


class TransferStoreOwnerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    member_id: UUID


class CreateOverrideRequest(BaseModel):
    """오버라이드 생성 요청. effective_from 생략 시 서버 now 주입."""

    # HACK: 대시보드 전격 수정 전까지 임시 다리. FE(greengorae-dashboard)가 열분석 버튼
    # 제거하면 이 probe 410 처리 전부 삭제 — kind Literal도 off/on/setpoint로 되돌릴 것.
    # "probe"는 DTO 레벨에서는 받아주고(422 방지), ManageOverrideUsecase.create에서 410으로 거절한다.
    kind: Literal["off", "on", "setpoint", "probe"]
    payload: Optional[dict[str, Any]] = None
    effective_from: Optional[datetime] = None
    effective_until: Optional[datetime] = None  # setpoint는 서버 계산, FE 값 무시

    @model_validator(mode="after")
    def validate_setpoint_payload(self) -> "CreateOverrideRequest":
        # setpoint일 때만 payload.target_temp_c 필수 + 물리적 안전범위(18~30℃) 강제.
        # 냉난방 오작동/장비 보호를 위해 입력 경계에서 못 박는다 (도메인까지 흘려보내지 않음).
        if self.kind == "setpoint":
            if self.payload is None or self.payload.get("target_temp_c") is None:
                raise ValueError(
                    "setpoint 오버라이드는 payload.target_temp_c가 필수입니다"
                )
            temp = self.payload["target_temp_c"]
            if not (18.0 <= float(temp) <= 30.0):
                raise ValueError(
                    f"target_temp_c 범위 오류: {temp} (허용: 18~30℃)"
                )
        return self
