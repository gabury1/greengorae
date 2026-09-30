"""대시보드/설치/제어 인바운드 REST 요청 DTO 모음."""

from datetime import date, time
from decimal import Decimal
from typing import Annotated, Any, Literal, Optional
from uuid import UUID

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.device import Device
from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.domain.models.member.enums.membership_status import MembershipStatus
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.member import Email
from app.core.domain.models.store.values.schedule import StoreSchedule
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.enums.zone_status import ZoneStatus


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
    # **생성·수정 양쪽에 같은 상한을 건다.** 한쪽만 걸면 POST 로 만든 긴 이름이 PATCH 에서
    # 422 로 막히는 비대칭이 생긴다 — 저장 컬럼이 `text` 라 DB 도 안 막는다.
    name: str = Field(max_length=Aircon.LENGTH_LIMITS["name"][1])
    brand: str = Field(max_length=Aircon.LENGTH_LIMITS["brand"][1])
    # 목록 밖 값도 받는다(F-15) — 여기서 거르는 것은 **길이뿐**이다.
    protocol: str = Field(max_length=Aircon.LENGTH_LIMITS["protocol"][1])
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
        # **비우기 금지 목록의 정본이 여기다.** 도메인이 들 수 없는 이유는 엔티티의
        # `change_profile(name=None)` 에서 `None` 이 "이번에 안 바꿈"이라 뜻이 정면충돌하기
        # 때문이다 — 여기서 422 로 안 거르면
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


class AssignHubRequest(BaseModel):
    mac_address: str
    name: str


def _validate_mac(v: Any) -> Any:
    """판정을 `MacAddress` 값객체에 넘기고 그 거절을 422 로 번역한다.

    무엇이 MAC 인가의 소유자는 값객체 하나다(`_validate_email` 과 같은 근거). 여기서 정규식을
    다시 적으면 규칙이 두 벌이 되고, 그 사이 값은 DTO 를 통과한 뒤 엔티티에서 raw pydantic
    `ValidationError` 로 터진다 — 그건 핸들러 셋 어디에도 안 걸려 **500** 이 된다.

    돌려주는 것은 **canonical 로 접힌 표기**다. 대장의 PK 라 표기가 흔들리면 같은 물건이 두
    줄로 갈리므로, 채널에서 이미 접어 안쪽으로 보낸다.
    """
    if not isinstance(v, str):
        return v
    try:
        return MacAddress.model_validate(v).value
    except ValidationError as invalid:
        # 값객체의 사유를 그대로 쓴다. `ValueError` 로 다시 던져야 pydantic 이 이 필드의
        # 오류로 접어 422 로 나간다 — 중첩 `ValidationError` 를 그대로 올리면 FastAPI 의
        # 본문 검증 밖이라 500 이 된다.
        raise ValueError(invalid.errors()[0]["msg"].removeprefix("Value error, ")) from invalid


class PlaceNodeOnHubRequest(BaseModel):
    """허브 화이트리스트 배치 요청 — `POST /stores/{store_id}/hubs/{hub_id}/nodes`.

    게이트(`RegistryGateService.require_in_registry`)는 대장 조회에만 `MacAddress` 로 정규화한
    값을 쓰고, 그 정규화된 값을 돌려주지 않으면 원자(`NodeRepository.attach`)에는
    **입력 문자열이 그대로** 내려간다. 소문자를 넣으면 devices·nodes 조회가 빈손이 되고
    `Node.place(mac_address=소문자)` 의 INSERT 가 `fk_nodes_mac_address_devices`(대장은
    대문자로 저장돼 있다)에 걸려 번역 없는 `IntegrityError`(500)가 난다 — 현장에서는
    esptool·GET 화면이 소문자를 보여 주므로 소문자 입력 확률이 낮지 않다. 그래서
    `RegisterDeviceRequest` 와 같은 자리로 둔다 — 형식 검증을 여기서 하고(422),
    `NodePlacementService.attach` 는 게이트가 돌려준 정규형(`device.mac_address`)을
    아래로 넘긴다(그 서비스 docstring 참조).
    """

    mac_address: str

    @field_validator("mac_address", mode="before")
    @classmethod
    def validate_mac_address(cls, v: Any) -> Any:
        # 현장 표기 중 하이픈 구분(`AA-BB-CC-DD-EE-FF`)이 섞여 들어온다.
        # `common/mac.py` 의 전역 정규화
        # (`canonical_mac`)는 콜론만 벗기고 하이픈은 모른다 — 거기를 고치면
        # `RegisterDeviceRequest` 등 이 함수를 공유하는 다른 채널의 규칙까지 바뀐다.
        # 그래서 **이 DTO 하나에서만** 하이픈을 콜론으로 바꾼 뒤 공용 판정
        # (`_validate_mac`)에 넘긴다 — 판정 규칙 자체는 여전히 한 곳(`MacAddress`)이다.
        if isinstance(v, str):
            v = v.replace("-", ":")
        return _validate_mac(v)


class RegisterDeviceRequest(BaseModel):
    """기기 대장 등록 요청 — 창고에 들어온 물건 한 대를 서버가 아는 것으로 만든다.

    NOTE **여기서 걸러도 대장 등록의 창구는 여전히 사람이다.** 종류를 기기가 자기신고하지 않고
    조립한 사람이 정하는 것이 이 API 의 설계다(부록 3.1) — 그래서 `device_type` 이 필수다.

    이 DTO 가 `dashboard_request.py` 에 사는 것은 라우터를 따라간 것이다. 짝인
    `device_request.py` 는 `/devices` 라우터(기기로 나가는 **명령**)의 입력 계약이고,
    이 창구는 `dashboard_router` 에 선다.
    """

    model_config = ConfigDict(extra="forbid")

    # 형식 판정의 정본은 `MacAddress` 값객체다 — 여기서는 그것을 빌려 쓰고 422 로 번역만 한다.
    mac_address: str
    # 어휘를 그대로 받는다 — 문자열로 받으면 목록 밖 값이 유즈케이스까지 내려간다.
    device_type: DeviceType
    # 상한의 정본은 엔티티다(`Device.MAX_LENGTHS`). 재는 것은 쓰기 경로의 몫이라 여기서 건다.
    model: Optional[str] = Field(default=None, max_length=Device.MAX_LENGTHS["model"])
    note: Optional[str] = Field(default=None, max_length=Device.MAX_LENGTHS["note"])
    # 상한을 안 거는 둘이다 — 일련번호는 제조사가 정하는 표기라 우리가 아는 길이가 없고,
    # 펌웨어 버전은 체계 자체가 아직 없다(설계 결정 D3). 엔티티에도 그 상수가 없어서,
    # 여기 숫자를 지어내면 정본 없는 제약이 채널에만 생긴다.
    serial_no: Optional[str] = None
    firmware_version: Optional[str] = None

    @field_validator("mac_address", mode="before")
    @classmethod
    def validate_mac_address(cls, v: Any) -> Any:
        return _validate_mac(v)

    @field_validator("serial_no", "model", "firmware_version", "note", mode="before")
    @classmethod
    def strip_optional_strings(cls, v: Any) -> Any:
        # 공백만 친 칸은 미입력과 같다 — 안 그러면 `serial_no=" "` 가 UNIQUE 한 자리를 먹는다.
        stripped = _strip_text(v)
        if stripped == "":
            return None
        return stripped


# 대장 창구의 경로 인자(`/devices/{mac}`) 타입. **본문 MAC 과 같은 규칙을 쓴다** — 경로에서만
# 표기가 안 접히면 `aabbccddee01` 로 부른 수정·삭제가 조용히 0행이 되고(자연키 PK 의 대가,
# 설계 제약 C1), 형식이 깨진 값은 안쪽 값객체에서 raw `ValidationError` 로 터져 500 이 된다.
# `Annotated` 로 다는 것은 FastAPI 가 경로 인자에도 pydantic 검증을 걸기 때문이고, 그래서
# 거절이 422 로 나간다.
MacPath = Annotated[str, BeforeValidator(_validate_mac)]


class UpdateDeviceRequest(BaseModel):
    """기기 대장 부분 수정 요청 — 메모 넷을 고치거나, **단독으로** 용도를 전환한다.

    NOTE **`mac_address`·`retired_at` 은 이 스키마에 없고, 그것이 계약이다.** 앞은 PK 이자
    배치 줄의 FK 대상이라 바꿀 수 없고(고치는 길은 삭제 후 재등록이다), 뒤는 필드 갱신이
    아니라 사건이라 전용 창구(`POST`/`DELETE /{mac}/retire`)를 지난다 —
    `{"retired_at": null}` 오타 한 번에 폐기가 되살아나면 안 된다. `extra="forbid"` 라
    본문에 실어 보내면 **조용히 무시되지 않고 422 로 거절**된다(설계문서 "조용히 무시 ⛔").

    NOTE **`device_type` 은 단독 전송만이다.** 그 판정은 여기가 아니라 유즈케이스가 진다 —
    다른 채널이 유즈케이스를 직접 불러도 같은 규칙이 걸려야 하고, 400 이라는 답도
    도메인 실패 카탈로그(`DEVICE_TYPE_CHANGE_NOT_ALONE`)가 소유한다.

    **빈 본문도 여기서 안 막는다.** 같은 이유이고, `{}` 는 스키마상 유효하다 —
    "안 보냄"과 "null 을 보냄"을 `model_fields_set` 으로 가르는 것이 이 DTO 의 일이다.
    """

    model_config = ConfigDict(extra="forbid")

    # 넷 다 기본이 None 이고, 생략과 명시적 null 은 `model_fields_set`(라우터의
    # `exclude_unset=True`)이 가른다. 여기서 `None` 은 "비워라" 다.
    device_type: Optional[DeviceType] = None
    model: Optional[str] = Field(default=None, max_length=Device.MAX_LENGTHS["model"])
    note: Optional[str] = Field(default=None, max_length=Device.MAX_LENGTHS["note"])
    # 상한을 안 거는 둘 — 근거는 `RegisterDeviceRequest` 의 같은 자리.
    serial_no: Optional[str] = None
    firmware_version: Optional[str] = None

    @field_validator("serial_no", "model", "firmware_version", "note", mode="before")
    @classmethod
    def strip_optional_strings(cls, v: Any) -> Any:
        # 공백만 친 칸은 비우기와 같다 — 안 그러면 `serial_no=" "` 가 UNIQUE 한 자리를 먹는다.
        stripped = _strip_text(v)
        if stripped == "":
            return None
        return stripped

    @field_validator("device_type", mode="before")
    @classmethod
    def reject_null_device_type(cls, v: Any) -> Any:
        # `{"device_type": null}` 은 "종류를 비워라" 인데 그런 상태가 없다(NOT NULL 컬럼이다).
        # 기본값과 같은 모양이라 안 막으면 **빈 본문과 구별되지 않는 no-op** 이 된다.
        if v is None:
            raise ValueError("device_type은 비울 수 없습니다.")
        return v


# ── 스케줄 / 오버라이드 요청 DTO ──────────────────────────────────────────

# 도메인 모델이 스키마 SoT이며 모든 검증 로직을 포함하므로 직접 사용
# (WHY: 어댑터→도메인 정방향 재사용. DTO를 따로 두면 도메인 규칙이 두 곳으로 갈려 표류함.)
StoreScheduleRequest = StoreSchedule


class CreateWorkOrderRequest(BaseModel):
    """설치 작업서 생성 요청 — 설치기사(계정 아닌 자유텍스트)와 이 설치에 묶을 허브·노드 id 목록.

    거는 것은 채널이 받아도 되는 모양(길이·형식·필수)뿐이고, 업무가 성립하는 값이냐는
    안쪽이 판정한다 — 장치가 하나도 없는 작업서를 거절하는 것은 여기가 아니라
    `CreateWorkOrderUsecase` 이고, 이름 trim 과 세 길이 상한의 정본은 엔티티
    (`WorkOrder.INSTALLER_NAME_MAX_LENGTH`·`INSTALLER_PHONE_MAX_LENGTH`·`NOTE_MAX_LENGTH`)다.
    여기 숫자는 그 사본이라 한쪽만 고치면 갈린다.

    - 필드 이름·타입·필수 여부는 채널 밖 클라이언트와의 계약이다. 바꾸면 보내오던 쪽이 깨진다.
    - 필드 `description` 은 인터페이스 명세에 그대로 실려 보내는 쪽이 읽는다.
    - NOTE: 같은 상한 위반이라도 답이 경로마다 다르다 — 이 DTO 를 지나는 wire 요청은 422,
      DTO 를 안 거치는 호출자가 엔티티 팩토리에 걸리면 400 이다.
    """

    installer_name: str = Field(
        min_length=1,
        max_length=100,
        description=(
            "설치 기사 이름. 보낸 문자열 기준 100자 이내여야 하며, 앞뒤 공백을 걷은 값이 기록된다. "
            "공백뿐이면 거부한다."
        ),
    )
    installer_phone: Optional[str] = Field(
        default=None,
        max_length=32,
        description="설치 기사 연락처. 32자 이내. 생략하거나 null 이면 연락처 없는 작업서로 만들어진다.",
    )
    scheduled_date: date = Field(description="방문 예정일(YYYY-MM-DD). 지난 날짜도 받는다.")
    note: Optional[str] = Field(
        default=None,
        max_length=500,
        description="설치 메모. 500자 이내. 생략하거나 null 이면 메모 없는 작업서로 만들어진다.",
    )
    # max_length=200: 한 작업서에 붙일 장치 수 상한 — 무제한 배열로 인한 페이로드 폭주 방지.
    hub_ids: list[UUID] = Field(
        default_factory=list,
        max_length=200,
        description=(
            "이 작업서에 묶을 허브 id 목록. 최대 200개이고 같은 id 를 두 번 보내면 한 번으로 접는다. "
            "생략하면 빈 목록이며, node_ids 와 함께 비어 있으면 거부한다."
        ),
    )
    node_ids: list[UUID] = Field(
        default_factory=list,
        max_length=200,
        description=(
            "이 작업서에 묶을 노드 id 목록. 최대 200개이고 같은 id 를 두 번 보내면 한 번으로 접는다. "
            "생략하면 빈 목록이며, hub_ids 와 함께 비어 있으면 거부한다."
        ),
    )

    @field_validator("installer_name")
    @classmethod
    def strip_installer_name(cls, v: str) -> str:
        """설치 기사 이름의 앞뒤 공백을 걷고, 공백뿐인 이름을 거절한다.

        NOTE: 길이 상한(`max_length=100`)은 이 검사보다 **먼저**, 걷기 전 문자열에 걸린다 —
        공백을 포함해 100자를 넘으면 걷어서 100자 이내가 되더라도 여기까지 오지 못한다.

        Args:
            v: 길이 제약을 통과한 이름 문자열.
        Returns:
            앞뒤 공백을 걷은 이름.
        Raises:
            ValueError: 걷고 나서 빈 문자열이면. pydantic 이 이 필드의 오류로 접어 422 로 낸다.
        """
        stripped = v.strip()
        if not stripped:
            raise ValueError("installer_name은 공백일 수 없습니다")
        return stripped


# 관리자가 **설정할 수 있는** 상태. 도메인 `MemberStatus` 의 부분집합이고, 빠진 값
# (`withdrawn`)은 전이 메서드가 없어 갈 수 없다. 나가는 값은 셋 다 담길 수 있으므로
# `MemberDetailResult.status` 는 enum 을 그대로 쓴다 — 여기만 좁다.
SettableMemberStatus = Literal["active", "suspended"]
# 역할·상태는 도메인 enum 을 그대로 쓴다 — pydantic 이 값을 검증하고 모르는 값은 422 다.
# **여기 값을 손으로 한 벌 더 적지 마라.** enum 이 늘면 조용히 갈린다.


def _strip_text(v: Any) -> Any:
    if isinstance(v, str):
        return v.strip()
    return v


def _validate_email(v: Any) -> Any:
    """판정을 `Email` 값객체에 넘기고 그 거절을 422 로 번역한다.

    무엇이 이메일인가의 소유자는 값객체 하나다. 규칙이 갈리면 상한이 320(DTO)과
    254(값객체)로 갈려 그 사이 길이는 DTO 를 통과한 뒤 엔티티에서 raw pydantic
    `ValidationError` 로 터졌고, 그건 핸들러 셋 어디에도 안 걸려 **500** 이 됐다(2026-08-04).
    """
    if not isinstance(v, str):
        return v
    try:
        return Email.model_validate(v).value
    except ValidationError as invalid:
        # 값객체의 사유를 그대로 쓴다. `ValueError` 로 다시 던져야 pydantic 이 이 필드의
        # 오류로 접어 422 로 나간다 — 중첩 `ValidationError` 를 그대로 올리면 FastAPI 의
        # 본문 검증 밖이라 500 이 된다.
        raise ValueError(invalid.errors()[0]["msg"].removeprefix("Value error, ")) from invalid


class UpdateDashboardMemberRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 길이 상한은 걸지 않는다 — `Email` 값객체가 RFC 5321 의 254 를 진다. 여기 320 을 함께
    # 두던 시절에 둘이 갈려 그 사이 값이 500 이 됐다.
    email: Optional[str] = None
    name: Optional[str] = Field(default=None, max_length=100)
    phone: Optional[str] = Field(default=None, max_length=32)
    is_platform_admin: Optional[bool] = None
    status: Optional[SettableMemberStatus] = None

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
    store_role: StoreRole = StoreRole.STAFF


class UpdateDashboardMembershipRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    store_role: Optional[StoreRole] = None
    status: Optional[MembershipStatus] = None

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


# --- 존(매장 안의 한 공간) ---
#
# 길이 상한의 정본이 여기다 — 에어컨과 갈리는 자리라 근거를 적는다. `Zone` 엔티티에는
# `LENGTH_LIMITS` 가 없고(값 규칙을 걸면 그 거절을 말할 자리가 엔티티 안에 필요해진다),
# 저장 컬럼도 `text` 라 DB 도 안 막는다. 그래서 지금 이 상한을 지는 것은 채널뿐이다
# (`Zone.rename` docstring 이 그 사실을 적어 뒀다). 100 인 근거는 에어컨 이름과 같은 값을
# 쓴 것이다 — 같은 화면에서 사람이 치는 같은 종류의 이름이라 다르게 둘 이유가 없다.
# 엔티티가 이 규칙을 가져가는 날 이 상수는 그쪽을 가리키게 바뀐다.
_ZONE_NAME_MAX_LENGTH = 100


def _clean_zone_name(v: Any) -> Any:
    """존 이름을 다듬고 비어 있으면 거절한다 — 생성·수정이 **같은 자리**를 쓴다.

    한쪽만 다듬으면 같은 이름이 만드는 경로에 따라 다른 글자로 저장돼 중복 판정이 갈린다
    (`Zone.provision`·`Zone.rename` 이 엔티티 쪽에서 같은 이유로 같은 규칙을 쓴다 — 다만
    저쪽은 공유 헬퍼가 아니라 각자 `name.strip()` 을 인라인으로 든다).
    제어 문자를 막는 것은 이름이 409 detail 과 감사 로그에 그대로 실려 나가기 때문이다.
    """
    if not isinstance(v, str):
        return v
    v = v.strip()
    if v == "":
        raise ValueError("name은 공백일 수 없습니다.")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in v):
        raise ValueError("name에 제어 문자를 사용할 수 없습니다.")
    return v


class CreateZoneRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=_ZONE_NAME_MAX_LENGTH)

    _normalize_name = field_validator("name", mode="before")(_clean_zone_name)


class UpdateZoneRequest(BaseModel):
    """존 부분 수정 — 고칠 수 있는 것은 이름과 상태 둘이다.

    둘 다 비울 수 없다. 라우터가 `model_dump(exclude_unset=True)` 로 넘기므로 **안 보낸 키는
    아예 사라지고**, 유즈케이스의 `NOT_SENT` 기본값이 그대로 남아 "안 보냄" 이 된다.
    """

    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(default=None, max_length=_ZONE_NAME_MAX_LENGTH)
    # 어휘를 그대로 받는다 — 문자열로 받으면 목록 밖 값이 유즈케이스까지 내려간다.
    status: Optional[ZoneStatus] = None

    _normalize_name = field_validator("name", mode="before")(_clean_zone_name)

    @model_validator(mode="after")
    def _validate_partial(self) -> "UpdateZoneRequest":
        if not self.model_fields_set:
            raise ValueError("수정할 필드가 최소 하나 있어야 합니다.")
        for field in ("name", "status"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field}은(는) 비울 수 없습니다.")
        return self


# --- 존 시간표(전환점) ---
#
# **모양만 본다.** 요일 1~7 · 설정 온도 안전 범위는 여기서 재지 않는다 — 그 규칙의 정본은
# `ZoneSchedule` 엔티티다(D4). 값을 넣는 채널이 넷이라(운영자 창구 · 점주 창구 · 이관 ·
# 피드백) 상한을 채널에 두면 규칙이 채널 수만큼 갈리고, 그때 *"여기선 되는데 저장이 거부"* 가
# 원인 없는 실패로 보인다. 존 이름 상한(`_ZONE_NAME_MAX_LENGTH`)이 반대편 사례인데, 그쪽은
# 엔티티도 저장 컬럼도 그 규칙을 안 지고 있어 채널이 유일한 가드다.
#
# 그래서 범위 밖 값의 답이 갈린다 — 모양 위반(타입·필드)은 여기서 422, 값 규칙 위반은
# 유즈케이스가 엔티티의 거절을 옮겨 400(`ZONE_SCHEDULE_INVALID`)이다.

# 한 번에 받을 편집 수의 상한 — 무제한 배열로 인한 페이로드 폭주만 막는 값이다(업무
# 규칙이 아니다). 요일 7 × 하루 144(편집 화면의 시각 스텝이 10분이라 하루가 144칸이다)가
# 이론상 최대이고, 실제는 존당 한 자릿수다(본죽 실측 6행).
_ZONE_SCHEDULE_MAX_OPS = 1008


class ZoneScheduleOpRequest(BaseModel):
    """편집 하나 — *"이 좌표를 세워라 · 고쳐라 · 지워라"*.

    `setpoint_c`·`rule` 이 **둘 다 없으면 끄기**다(S3 — 저장 모델이 별도 플래그를 두지
    않으므로 여기서도 그 모양을 가르지 않는다). 그래서 `UPDATE` 는 *"안 바꿈"* 을 표현하지
    못하고, 바꾼 뒤의 상태를 통째로 싣는다. `memo` 도 같은 자리다.

    `kind` 로 종류를 직접 말할 수 있다. 안 실으면 `setpoint_c`·`rule` 의 모양에서 서버가
    정한다(점주 앱 창구 `MobileZoneScheduleOpRequest` 와 같은 규칙이다). 자동제어 중지
    (`MANUAL`)는 `kind` 를 실어야만 세워지고, 이미 `MANUAL` 인 전환점을 `kind` 없이 고치려는
    `UPDATE` 는 409 다.
    """

    model_config = ConfigDict(extra="forbid")

    op: Literal["CREATE", "UPDATE", "DELETE"] = Field(
        description="편집 종류. 시각을 옮기는 편집도 UPDATE 다(지우고 다시 세우지 않는다)."
    )
    iso_weekday: int = Field(description="1=월 … 7=일. 편집이 가리키는 지금 좌표의 요일.")
    at: time = Field(description="편집이 가리키는 지금 좌표의 시각(HH:MM 또는 HH:MM:SS).")
    to_iso_weekday: Optional[int] = Field(default=None, description="UPDATE 가 옮길 요일. 생략하면 제자리.")
    to_at: Optional[time] = Field(default=None, description="UPDATE 가 옮길 시각. 생략하면 제자리.")
    kind: Optional[ScheduleKind] = Field(
        default=None,
        description=(
            "CREATE·UPDATE 가 저장할 전환점의 종류. `setpoint_c`·`rule` 과 맞아야 한다 — "
            "SETPOINT 는 `setpoint_c` 만, RULE 은 `rule` 만, OFF·MANUAL 은 둘 다 없이 싣는다. "
            "생략하거나 null 이면 그 둘의 모양에서 정한다(SETPOINT·RULE·OFF 중 하나이고 "
            "MANUAL 은 나오지 않는다). 저장된 종류가 MANUAL 인 전환점을 고치는 UPDATE 는 "
            "이 칸을 실어야 한다 — 안 실으면 409 ZONE_SCHEDULE_KIND_REQUIRED."
        ),
    )
    setpoint_c: Optional[int] = Field(
        default=None,
        description=(
            "CREATE·UPDATE 가 저장할 설정 온도(℃). `rule` 과 함께 실을 수 없다. 둘 다 "
            "생략하거나 null 이면 그 시각부터 끈다."
        ),
    )
    # 모양만 본다 — 조건 개수·비교·범위 같은 값 규칙은 여기서 안 잰다. 그 규칙의 주인은
    # 도메인 `ZoneScheduleRule` 하나이고, 여기서 재면 두 벌이 된다(모듈 상단 주석).
    rule: Optional[dict] = Field(
        default=None,
        description=(
            'CREATE·UPDATE 가 저장할 규칙(S3) — `{"rules": [...]}` 모양. `setpoint_c` 와 '
            "함께 실을 수 없다. 조건은 1~2개이고 AT_LEAST·AT_MOST 각 최대 1개다."
        ),
    )
    # 길이 상한을 여기서 안 건다 — 그 규칙의 주인은 `ZoneSchedule` 하나다(모바일 갈래와
    # 같은 자리). 이 칸은 점주 앱이 적는 것이지만 시간표를 저장하는 유즈케이스가 하나라
    # 운영자 창구도 같은 칸을 받는다.
    memo: Optional[str] = Field(
        default=None,
        description=(
            "CREATE·UPDATE 가 저장할 메모 — 그 전환점에 이 값을 고른 까닭. "
            "생략하거나 null 이면 안 적은 것이고, UPDATE 에서는 적혀 있던 메모를 지운다."
        ),
    )


class SaveZoneScheduleRequest(BaseModel):
    """존 시간표 편집 요청 — **편집 목록**이다(D6 정정, 2026-08-24).

    통짜 교체가 아니다. 보낸 편집만 적용되고 안 보낸 좌표는 그대로 남는다 — 화면이 시간표
    전체를 다시 보낼 필요가 없고, 서버도 *"무엇이 지워졌나"* 를 대조로 추론하지 않는다.

    **순서가 뜻을 가진다.** 좌표를 서로 넘겨주는 편집(`07:00`을 `06:50`으로 옮기고 그 자리에
    새 전환점)은 보낸 차례대로 적용돼야 성립한다. 서버는 재배열하지 않는다.
    """

    model_config = ConfigDict(extra="forbid")

    ops: list[ZoneScheduleOpRequest] = Field(
        default_factory=list,
        max_length=_ZONE_SCHEDULE_MAX_OPS,
        description=(
            f"적용할 편집들, 보낸 순서대로. 최대 {_ZONE_SCHEDULE_MAX_OPS}개다. "
            "생략하거나 빈 목록이면 아무것도 하지 않는다."
        ),
    )
