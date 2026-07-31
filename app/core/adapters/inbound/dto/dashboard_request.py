"""대시보드/설치/제어 인바운드 REST 요청 DTO 모음.

목적: FastAPI 라우터가 받는 JSON 본문을 Pydantic 모델로 파싱·검증해 유스케이스에 넘길
안전한 입력을 만든다. 핵심 책임은 (1) 형식·길이·범위 검증, (2) 문자열 정규화(trim/lower),
(3) PATCH류의 omitted vs explicit-null 구분(model_fields_set), (4) 로그 인젝션 방지용
제어문자 차단이다.

주요 협력자: pydantic(BaseModel/validator), 도메인 모델 StoreSchedule(스케줄 요청의
스키마 SoT로 그대로 재사용). 실제 사용처인 라우터·유스케이스는 이 파일이 알지 못한다
(입력 계약만 정의, 조율은 상위 레이어 몫).
"""

from datetime import date
from decimal import Decimal
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.store.values.schedule import StoreSchedule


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
    # 상한·범위의 정본은 엔티티다(`Aircon.LENGTH_LIMITS`·`RATED_KW_LIMITS`).
    # 전에는 생성 쪽에만 길이 제한이 없어, POST 로 만든 긴 이름이 PATCH 에서는 422 로
    # 막히는 비대칭이 있었다(저장 컬럼이 `text` 라 DB 도 안 막는다).
    name: str = Field(max_length=Aircon.LENGTH_LIMITS["name"][1])
    brand: str = Field(max_length=Aircon.LENGTH_LIMITS["brand"][1])
    protocol: str
    # `gt=0` 이 아니라 하한을 쓰는 이유: 저장 컬럼이 `numeric(10, 2)` 라 `0.004` 는
    # 파이썬에서 양수여도 저장되며 `0.00` 으로 반올림돼 CHECK 를 위반한다.
    rated_kw: Decimal = Field(ge=Aircon.RATED_KW_LIMITS[0], le=Aircon.RATED_KW_LIMITS[1])
    model: Optional[str] = Field(default=None, max_length=Aircon.LENGTH_LIMITS["model"][1])
    install_location: Optional[str] = Field(
        default=None, max_length=Aircon.LENGTH_LIMITS["install_location"][1]
    )


# 비울 수 없는 에어컨 필드 — `UpdateAirconRequest._validate_partial` 이 읽는다.
# 클래스 본문의 밑줄 이름은 pydantic v2 가 private attribute 로 잡으므로 모듈 상수로 둔다.
_NON_CLEARABLE_AIRCON_FIELDS: tuple[str, ...] = ("name", "brand")


class UpdateAirconRequest(BaseModel):
    # 4개 필드 모두 default=None + model_fields_set으로 omitted vs explicit-null을 구분한다.
    # (pydantic v2 표준: explicit None을 보내면 해당 키가 model_fields_set에 포함됨.)
    #
    # extra="forbid": 스키마에 없는 필드(예: rated_kw, protocol)가 섞여 들어오면 422로
    # 거부한다 — 스펠링 실수나 다른 리소스의 필드를 조용히 무시하지 않고 드러낸다. (codex Medium)
    model_config = ConfigDict(extra="forbid")

    # 상한의 정본은 엔티티다(`Aircon.LENGTH_LIMITS`) — 여기 리터럴로 다시 적으면 같은
    # 위반이 채널에서는 422, 도메인에서는 AppException 으로 갈린다.
    name: Optional[str] = Field(default=None, max_length=Aircon.LENGTH_LIMITS["name"][1])
    brand: Optional[str] = Field(default=None, max_length=Aircon.LENGTH_LIMITS["brand"][1])
    model: Optional[str] = Field(default=None, max_length=Aircon.LENGTH_LIMITS["model"][1])
    install_location: Optional[str] = Field(
        default=None, max_length=Aircon.LENGTH_LIMITS["install_location"][1]
    )

    @field_validator("name", mode="before")
    @classmethod
    def _clean_name(cls, v: Any) -> Any:
        if isinstance(v, str):
            v = v.strip()
            if v == "":
                raise ValueError("name은 공백일 수 없습니다.")
            # 제어 문자 차단 — 409 conflict detail에 name이 그대로 echo되므로
            # 개행/제어문자를 허용하면 로그 인젝션 벡터가 된다. (codex High)
            if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in v.strip()):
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
        # **비우기 금지 목록의 정본이 여기다.** 전에는 도메인이
        # `Aircon.NON_CLEARABLE_FIELDS` 로 들고 있었지만, 엔티티의 `change_profile(name=None)`
        # 에서 `None` 은 "이번에 안 바꿈"이라 뜻이 정면충돌한다 — 여기서 422 로 안 거르면
        # 명시적 null 이 거부 대신 **조용한 no-op** 이 된다. 채널이 자기 계약으로 진다.
        # → explicit-null로 왔는지(provided에 포함 + 값 None)를 체크해 구분.
        for non_nullable in _NON_CLEARABLE_AIRCON_FIELDS:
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


DashboardMemberStatusLiteral = Literal["active", "suspended"]
DashboardMembershipRole = Literal["owner", "manager", "staff", "viewer"]
DashboardMembershipStatus = Literal["active", "archived"]


def _strip_text(v: Any) -> Any:
    if isinstance(v, str):
        return v.strip()
    return v


def _validate_email(v: Any) -> Any:
    # 형식 검증 전용. 완전한 RFC 파싱이 아니라 "@ 존재/양끝 아님" 수준의 방어선으로
    # 명백한 오입력을 422로 차단한다. strip+lower 정규화는 유스케이스로 옮겼으므로(B-2)
    # 여기서는 검증만 하고 원문을 그대로 반환한다 — 저장 전 정규화는
    # domain/services/auth_service.normalize_email이 Create/Update 유스케이스에서 수행.
    if isinstance(v, str):
        # 제어문자 차단은 **원문 v 기준**이어야 한다 — 반환값이 원문이기 때문이다(B-2).
        # v.strip()으로 만든 probe로 검사하면 양끝 제어문자(\r\n·\t·\x1f 등)를 strip이
        # 먼저 떼어내 검사를 통과시키는데, 반환은 원문이라 그 CRLF가 그대로 흘러나가
        # "email이 에러 detail/로그에 echo될 때 로그 인젝션" 방벽이 뚫린다.
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in v):
            raise ValueError("email에 제어 문자를 사용할 수 없습니다")
        # @ 존재/양끝 형식 검증은 공백·대소문자에 안 흔들리게 정규화 형태로 본다.
        probe = v.strip().lower()
        if not probe or "@" not in probe or probe.startswith("@") or probe.endswith("@"):
            raise ValueError("email 형식이 올바르지 않습니다")
        return v
    return v


class UpdateDashboardMemberRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Optional[str] = Field(default=None, max_length=320)
    name: Optional[str] = Field(default=None, max_length=100)
    phone: Optional[str] = Field(default=None, max_length=32)
    is_platform_admin: Optional[bool] = None
    status: Optional[DashboardMemberStatusLiteral] = None

    @field_validator("email", mode="before")
    @classmethod
    def validate_optional_email(cls, v: Any) -> Any:
        # PATCH: None(미입력)은 그대로 통과, 값이 있으면 형식만 검증(정규화는 유스케이스).
        if v is None:
            return None
        return _validate_email(v)

    @field_validator("name", "phone", mode="before")
    @classmethod
    def strip_optional_strings(cls, v: Any) -> Any:
        stripped = _strip_text(v)
        if stripped == "":
            return None
        return stripped

    @model_validator(mode="after")
    def validate_partial(self) -> "UpdateDashboardMemberRequest":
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
