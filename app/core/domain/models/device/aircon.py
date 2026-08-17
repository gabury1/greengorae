"""domain · Entity — 에어컨.

매장에 설치된 에어컨 유닛. 식별자로 추적되고 가동 상태가 전이하므로 엔티티다.

**응답으로 곧장 나가지는 않는다 — 사이에 DTO 가 있다.** 채널이 읽는 것은
`AirconDetailResult`(등록·수정 응답)·`AirconWithNodesResult`(상세·목록)이고, 그 조립은
`AirconDetailResult.of()` 가 **필드를 하나씩 골라 담는다.** 그래서 여기 필드를 더해도
응답에는 안 나간다 — 실제로 이 판이 더한 `zone_id` 가 그 자리에 없다. 반대로 여기 있는
필드의 이름 변경·삭제는 그 `of()` 를 함께 안 고치면 즉시 터진다(격자 §2).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import ClassVar, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from uuid6 import uuid7

from app.common.error import AppException, DeviceErrorCode
from app.common.partial_update import NOT_SENT
from app.core.domain.models.device.enums.aircon_protocol import AirconProtocol
from app.core.domain.models.device.enums.aircon_status import AirconStatus


class Aircon(BaseModel):
    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    # 사용자 입력 필드의 길이 범위 (최소, 최대).
    #
    # **필드 제약이 아니라 쓰기 경로 검사다.** 필드에 걸면 저장소 복원 경로에도 걸려
    # 상한 밖 옛 행 하나가 그 에어컨 조회를 통째로 터뜨린다. 저장 컬럼이 `text` 라 DB 쪽
    # 짝도 없다 — 배선 전환 뒤 마이그레이션으로 맞춘다.
    #
    # 최소가 1 인 이유: 이름 1자짜리가 프로덕션에 실재한다(2026-07-30 실측 — 이름 1~12자·
    # 브랜드 2~7자로 상한에 한참 못 미친다). 빈 값은 `…FIELD_EMPTY` 가 따로 막는다.
    LENGTH_LIMITS: ClassVar[dict[str, tuple[int, int]]] = {
        "name": (1, 100),
        "brand": (1, 100),
        "model": (1, 200),
        "install_location": (1, 200),
        # NOTE **이 하나는 채널만 검사한다.** 목록 밖 값을 받는 것이 오늘의 계약이라
        # (`register_as_submitted` · 백로그 F-15) 엔티티 팩토리가 protocol 을 안 다듬는다.
        # 그래도 상한은 둔다 — 저장 컬럼이 `Text` 라 아무 길이나 들어가고, 그 값이 그대로
        # 펌웨어로 나간다. 50 인 근거는 프로덕션 실측이다: 목록 밖 최장값이
        # `TCL112AC123231312123`(20자)이라 기존 행을 다시 등록하는 길을 막지 않는다.
        "protocol": (1, 50),
    }

    # `> 0` 이 아니라 범위인 이유: 저장 컬럼이 `numeric(10, 2)` 라 CHECK 가 **반올림 뒤**
    # 값에 걸린다. `0.004` 는 파이썬에서 양수지만 `0.00` 으로 저장돼 위반이고, `10^8` 이상은
    # overflow 다. (실측: 저장된 값 2.50~14.50)
    RATED_KW_LIMITS: ClassVar[tuple[Decimal, Decimal]] = (
        Decimal("0.01"),
        Decimal("99999999.99"),
    )

    id: UUID
    store_id: UUID
    # 소속 존. 미배정이 `None` 이고 그것이 기본이다 — 존은 매장이 나중에 여는 개념이라
    # 에어컨이 먼저 존재하고 배정이 뒤따른다(`aircons.zone_id` nullable, 20260814_0001).
    #
    # 관계가 **1:N** 이라 이 컬럼 하나가 배정의 전부다(관계 테이블이 없다) — 한 대를
    # 붙이거나 떼는 것이 단일 UPDATE 한 문장이고, 그 전이는 아래 `enter_zone`/`leave_zone`
    # 이 진다.
    zone_id: Optional[UUID] = None
    name: str
    brand: str
    # `AirconProtocol` 이 아니라 `str` 이다 — 목록 밖 값(`TCL112AC123231312123`)이 실제로
    # 저장돼 있어 조이면 그 행 조회가 터진다. 어휘는 못박되 검사는 쓰기 경로에서만 건다.
    protocol: str
    model: Optional[str] = None
    rated_kw: Optional[Decimal] = (
        None  # 정격 냉방출력(kW). 금전 정밀도가 아니라도 반올림 오차 회피 위해 Decimal
    )
    install_location: Optional[str] = None
    # 신규 에어컨 초기 상태의 단일 진실원 — 두 팩토리가 이 값으로 태어나게 하고,
    # 어댑터는 엔티티가 든 status 를 그대로 저장한다.
    status: AirconStatus = AirconStatus.ACTIVE
    created_at: datetime
    updated_at: datetime

    # ── 생성 ────────────────────────────────────────────────────────────────

    @classmethod
    def register(
        cls,
        *,
        store_id: UUID,
        name: str,
        brand: str,
        protocol: str,
        rated_kw: Decimal,
        now: datetime,
        model: str | None = None,
        install_location: str | None = None,
    ) -> Aircon:
        """에어컨을 **값 규칙을 걸어** 등록한다. 바로 가동 대상으로 태어난다.

        값 규칙은 `change_*` 와 같은 자리를 쓴다 — 생성만 느슨하면 규칙을 어긴 에어컨이
        태어나고 그 뒤 수정할 때마다 걸린다. 식별자는 여기서 만든다.

        매장 실재·이름 중복은 묻지 않는다 — 조회가 필요하거나 여러 행에 걸친다.

        NOTE **`app/` 에서 이 팩토리를 부르는 곳은 지금 0이다. 그래도 지우지 마라.**
        죽은 코드가 아니라 **아직 안 켠 엄격한 팩토리**다. 오늘의 생성 경로는 옆의
        `register_as_submitted` 를 탄다 — 프로덕션에 목록 밖 값이 실재해
        (`aircons.protocol = 'TCL112AC123231312123'`, 2026-07-30 실측) 켤지 말지가
        별건으로 미뤄져 있다. 켜는 방법은 `AirconService.create` 가
        `register_as_submitted` 대신 이것을 다시 타게 하는 것 하나다(백로그 F-15).
        세는 법: `grep -rn "Aircon\\.register" app --include=*.py`. **부재를 직접 grep 하지
        않는다** — `Aircon\\.register\\(` 로 좁히면 빈 출력이 돌아오는데, 그것이 "안 불린다"
        인지 "팩토리 이름이 바뀌어 명령이 썩었다"인지 구별할 수 없다. 위 명령은 이 이름에
        닿는 자리를 뱉으므로, 오늘의 생산 호출이 `aircon_service.AirconService.create` 의
        `register_as_submitted` 쪽이라는 것을 그 출력에서 읽는다.

        Raises:
            AppException: 이름·브랜드가 공백뿐이면 AIRCON_PROFILE_FIELD_EMPTY,
                상한을 넘으면 AIRCON_PROFILE_FIELD_TOO_LONG,
                프로토콜이 목록 밖이면 UNSUPPORTED_PROTOCOL,
                정격출력이 범위 밖이면 AIRCON_RATED_KW_INVALID.
        """
        return cls(
            id=uuid7(),
            store_id=store_id,
            name=cls._clean("name", name),
            brand=cls._clean("brand", brand),
            protocol=cls.ensure_protocol(protocol),
            rated_kw=cls.ensure_rated_kw(rated_kw),
            model=cls._clean_optional("model", model),
            install_location=cls._clean_optional("install_location", install_location),
            status=AirconStatus.ACTIVE,
            created_at=now,
            updated_at=now,
        )

    @classmethod
    def register_as_submitted(
        cls,
        *,
        store_id: UUID,
        name: str,
        brand: str,
        protocol: str,
        rated_kw: Decimal,
        now: datetime,
        model: str | None = None,
        install_location: str | None = None,
    ) -> Aircon:
        """에어컨을 **받은 값 그대로** 등록한다. 오늘의 생성 경로가 쓰는 팩토리다.

        `register` 와 같은 에어컨을 만들되 값 규칙을 하나도 걸지 않는다 — 목록 밖
        `protocol`, 공백뿐인 `name`·`brand`, 앞뒤 공백, 공백뿐인 `model`·
        `install_location` 이 전부 손대지 않은 채로 저장된다. 식별자·초기 상태·시각은
        `register` 와 같다(여기서 만들고, 저장소는 엔티티가 든 값을 그대로 쓴다).

        **왜 관대한가**: `POST /dashboard/stores/{id}/aircons` 가 목록 밖 protocol·공백
        이름을 200 으로 받고 name/brand 를 trim 하지 않는 것이 오늘의 계약이기 때문이다.
        프로덕션에 목록 밖 protocol 이 실재해서(`TCL112AC123231312123`, 2026-07-30 실측)
        검증을 켜면 FE 가 그 값으로 재등록하는 길이 막힌다.
        **이건 바람직한 상태가 아니라 현행 계약이다** — 조일 때는 `register` 를 다시
        태우고 FE 영향과 기존 값을 함께 판단한다(백로그 F-15).

        엔티티를 건너뛰지 않는 이유: 관대한 것은 값 규칙뿐이고, 식별자·시각·초기 상태의
        단일 진실원은 여전히 엔티티여야 하기 때문이다. C 슬롯 계약(`create(aircon)`)도
        그대로 선다.

        Args:
            protocol: `AirconProtocol` 목록 밖 값도 그대로 받는다.
            name, brand: 공백뿐이어도, 앞뒤에 공백이 붙어 있어도 그대로 받는다.
            rated_kw: 저장 가능 범위를 여기서 묻지 않는다 — 범위 밖이면 DB CHECK 가
                `IntegrityError` 로 터진다(채널 DTO 가 앞에서 422 로 막고 있다).
        Returns:
            ACTIVE 상태로 태어난 에어컨. 아직 저장되지 않았다.
        Raises:
            없음. 값 때문에 여기서 실패하는 경우는 만들지 않는다.
        """
        return cls(
            id=uuid7(),
            store_id=store_id,
            name=name,
            brand=brand,
            protocol=protocol,
            rated_kw=rated_kw,
            model=model,
            install_location=install_location,
            status=AirconStatus.ACTIVE,
            created_at=now,
            updated_at=now,
        )

    # ── 질문 — 이 에어컨에게 무엇을 물을 수 있나 ───────────────────────────

    def is_operable(self) -> bool:
        """가동 대상인가.

        흩어진 `.status == "ACTIVE"` 리터럴(격자 §4)은 전부 SQL WHERE 라 이것으로
        대체할 수 없다. 파이썬 쪽 판정이 생길 때 갈 자리를 미리 둔 것이다.
        """
        return self.status.is_operable

    def supports_protocol(self) -> bool:
        """제 프로토콜을 우리가 다룰 수 있나. 목록 밖 값을 읽어도 터지지 않는다."""
        return AirconProtocol.supports(self.protocol)

    # ── 상태 변경 — 무엇을 바꿀 수 있는지는 시그니처가 말한다 ──────────────
    #
    # **`None` 의 뜻이 다른 필드는 메서드를 가른다**(`Store.change_floor_area` 와 같은
    # 근거). 센티널로 한 메서드에 몰면 인자 타입이 전부 `Any` 가 되어 시그니처가 계약을
    # 말하지 못한다. 대신 한 PATCH 가 여러 호출로 갈리므로, 부르는 쪽이 "하나라도
    # 바뀌었나"를 센다(member 쪽 실물: `Member.change` 의 `touched`).
    #
    # **바꿀 수 있는 필드 목록을 문자열 튜플로 따로 들지 않는다.** 목록을 따로 들면 그
    # 목록만 읽고 이 타입을 우회할 수 있다. 파라미터로 두면 우회할 자리가 없다
    # (`Store.change_profile` 이 같은 모양이다).
    # "비울 수 없는 필드를 비우기"(`{"name": null}`) 거부는 인바운드 DTO
    # (`UpdateAirconRequest`)가 자기 계약으로 진다 — 거기서 걸러야 조용한 no-op 대신
    # 422 로 남는다.
    #
    # **값이 그대로면 조용한 no-op 이다** — 예외가 아니다.
    # `{"name": 기존값, "model": "새값"}` 같은 부분 PATCH 가 200 이어야 하고,
    # 이 레포의 정본 PATCH 예제(wire 스냅샷 `dashboard_update_aircon`)가 무변경
    # rename 이다. "보냈는데 값이 같다"는 오류가 아니라 정상 사용이다.
    # 빈 PATCH 거부는 DTO(`extra="forbid"` + `model_fields_set`, 이미 422)가 진다.

    def change(
        self,
        *,
        now: datetime,
        name: str | None = NOT_SENT,
        brand: str | None = NOT_SENT,
        model: str | None = NOT_SENT,
        install_location: str | None = NOT_SENT,
    ) -> None:
        """PATCH 한 건을 적용한다 — **요청의 어느 키가 어느 행위인가**를 여기서 가른다.

        네 필드가 두 규칙으로 갈린다. 그 차이가 이 메서드의 존재 이유다.

            name · brand              비울 수 없다. 공백은 거부
            model · install_location  비울 수 있다. `None` 은 "모름으로 되돌림"

        이 갈래를 응용 층에 두면 두 규칙이 `if "x" in fields:` 라는 같은 모양으로 보여,
        어느 것이 잉여이고 어느 것이 안전장치인지 코드만 봐서는 구별할 수 없다.

        **인자 이름이 곧 요청 필드명이다** — 호출부가 `**fields` 로 언팩한다. 모르는 키는
        `TypeError` 가 되므로 채널(`UpdateAirconRequest`, `extra="forbid"`)이 먼저 막아야 한다.

        Raises:
            AppException: 공백뿐이면 AIRCON_PROFILE_FIELD_EMPTY, 상한을 넘으면
                …_TOO_LONG / …_TOO_SHORT.
        """
        # 비울 수 없는 둘은 한 번에 넘긴다 — `change_profile` 이 `None` 을 "안 바꿈" 으로
        # 읽으므로 표식을 그 자리 값으로 바꿔 준다.
        if name is not NOT_SENT or brand is not NOT_SENT:
            self.change_profile(
                name=None if name is NOT_SENT else name,
                brand=None if brand is NOT_SENT else brand,
                now=now,
            )
        # 비울 수 있는 둘은 **보냈을 때만** 부른다. 안 보낸 것을 넘기면 그게 곧 비우기다.
        if model is not NOT_SENT:
            self.change_model(model, now=now)
        if install_location is not NOT_SENT:
            self.change_install_location(install_location, now=now)

    def change_profile(
        self,
        *,
        name: str | None = None,
        brand: str | None = None,
        now: datetime,
    ) -> None:
        """이름·제조사를 바꾼다. **비울 수 없다** — `None` 은 "이번에 안 바꿈"이다.

        값이 지금과 같으면 조용히 아무것도 하지 않는다(`updated_at` 도 안 움직인다 —
        안 바뀐 행의 수정 시각이 흐려지면 "언제 바뀐 에어컨인가"를 못 읽는다).

        Raises:
            AppException: 공백뿐이면 AIRCON_PROFILE_FIELD_EMPTY, 상한을 넘으면
                …_TOO_LONG.
        """
        changed: dict[str, str] = {}
        for field, value in (("name", name), ("brand", brand)):
            if value is None:
                continue
            cleaned = self._clean(field, value)
            if cleaned != getattr(self, field):
                changed[field] = cleaned

        # 값 검사는 위에서 이미 다 돌았다 — 상한을 넘긴 같은 값은 여전히 거부된다.
        if not changed:
            return

        for field, value in changed.items():
            setattr(self, field, value)
        self.updated_at = now

    def change_model(self, model: str | None, *, now: datetime) -> None:
        """모델명을 바꾼다. **비울 수 있다** — `None`·공백은 "모름으로 되돌림"이다.

        값이 지금과 같으면 조용한 no-op(`change_profile` 과 같은 계약). 이미 비어 있는데
        또 비우는 `{"model": null}` 도 오늘 200 이라 그 계약을 그대로 잇는다.

        Raises:
            AppException: 상한을 넘으면 AIRCON_PROFILE_FIELD_TOO_LONG.
        """
        cleaned = self._clean_optional("model", model)
        if cleaned == self.model:
            return
        self.model = cleaned
        self.updated_at = now

    def change_install_location(self, location: str | None, *, now: datetime) -> None:
        """설치 위치를 바꾼다. **비울 수 있다**(`change_model` 과 같은 계약).

        Raises:
            AppException: 상한을 넘으면 AIRCON_PROFILE_FIELD_TOO_LONG.
        """
        cleaned = self._clean_optional("install_location", location)
        if cleaned == self.install_location:
            return
        self.install_location = cleaned
        self.updated_at = now

    # ── 소속 존 — 프로필 수정과 다른 축이다 ────────────────────────────────
    #
    # **이름에 `assign` 을 안 쓴다.** 이 레포에서 `assign` 은 **허브→매장 소속**을 뜻하고
    # (`Hub.assign_to_store`), 같은 낱말을 다른 관계에 겹쳐 쓰면 어느 소속인지 이름만으로
    # 못 읽는다. 창구 어휘(배정/해제)와 엔티티 어휘(들어간다/떠난다)가 갈리는 것은 그
    # 때문이다 — 배정을 시키는 것은 존 창구고, 그때 움직이는 것은 이 에어컨의 소속이다.
    #
    # **둘 다 `now` 를 안 받고 `updated_at` 을 안 움직인다 — 결정이다.** 배정이 바뀐 것은
    # 이 에어컨의 프로필이 바뀐 것이 아니다. 움직이면 "언제 바뀐 에어컨인가"가 흐려진다 —
    # 마이그레이션 `20260814_0001` 이 이 칸을 채우면서 같은 근거로 같은 선택을 했다
    # (그 파일이 "`aircons.updated_at` 은 안 건드린다" 를 명시한다). 인자를 안 받는 것이 그
    # 결정을 시그니처에
    # 새기는 자리다: 받아 두면 안 쓰는 인자가 되고, 다음 사람이 그것으로 시각을 찍는다.

    def enter_zone(self, zone_id: UUID) -> None:
        """이 에어컨을 존 하나에 배정한다.

        관계가 1:N 이라 **다른 존에 있었으면 그 존을 떠난다** — 두 존에 동시에 속할 수
        없고, 이 대입 하나가 곧 "떼고 붙이기" 다. 이미 그 존이면 조용한 no-op 이다.

        존 실재·매장 경계는 여기서 묻지 않는다 — 인스턴스가 답할 수 없는 판정이라
        창구(`AssignAirconToZoneUsecase`)와 저장소의 잠그는 술어가 함께 진다.
        """
        self.zone_id = zone_id

    def leave_zone(self) -> None:
        """소속 존을 비운다. 이미 미배정이면 조용한 no-op 이다.

        **"그 존에 있었나"는 여기서 묻지 않는다.** 뗄 대상 존은 인자가 아니라 요청의 경로
        자원이고, 그 일치 판정은 잠근 행을 보고 창구가 진다
        (`DetachAirconFromZoneUsecase`) — 판정을 여기 넣으면 존 어휘(`ZoneErrorCode`)가
        device 엔티티로 들어온다.
        """
        self.zone_id = None

    # ── 값 규칙 — 인스턴스가 없어도 물을 수 있다 ───────────────────────────
    #
    # 설정 명령을 만드는 쪽은 값만 들고 에어컨을 조회하지 않는다.

    @classmethod
    def ensure_rated_kw(cls, rated_kw: Decimal) -> Decimal:
        """정격 냉방출력이 저장 가능한 범위인지 확인하고 그대로 돌려준다.

        Raises:
            AppException: 범위 밖이면 DeviceErrorCode.AIRCON_RATED_KW_INVALID.
        """
        minimum, maximum = cls.RATED_KW_LIMITS
        if not (minimum <= rated_kw <= maximum):
            raise AppException(DeviceErrorCode.AIRCON_RATED_KW_INVALID)
        return rated_kw

    @classmethod
    def ensure_protocol(cls, protocol: str) -> str:
        """지원하는 프로토콜인지 확인하고 그대로 돌려준다.

        Raises:
            AppException: 목록 밖이면 DeviceErrorCode.UNSUPPORTED_PROTOCOL.
        """
        if not AirconProtocol.supports(protocol):
            raise AppException(DeviceErrorCode.UNSUPPORTED_PROTOCOL)
        return protocol

    @classmethod
    def decode_type_for(cls, protocol: str) -> int:
        """허브 펌웨어가 소비하는 `decode_type` 숫자를 낸다.

        Raises:
            AppException: 모르는 프로토콜이면 UNSUPPORTED_PROTOCOL — 기본값으로
                흘려보내면 허브가 엉뚱한 신호를 쏜다.
        """
        return AirconProtocol(cls.ensure_protocol(protocol)).decode_type

    # ── 내부 — 생성과 수정이 같은 규칙을 쓰게 하는 자리 ────────────────────

    @classmethod
    def _clean(cls, field: str, value: str) -> str:
        """필수 입력을 다듬고 검사한다. 공백을 먼저 털고 길이를 잰다.

        Raises:
            AppException: 공백뿐이거나 문자열이 아니면 AIRCON_PROFILE_FIELD_EMPTY,
                범위를 벗어나면 …_TOO_SHORT / …_TOO_LONG.
        """
        # 문자열이 아니면 `.strip()` 이 AttributeError(500) 를 낸다 — 업무 실패로 돌린다.
        cleaned = value.strip() if isinstance(value, str) else ""
        if not cleaned:
            raise AppException(DeviceErrorCode.AIRCON_PROFILE_FIELD_EMPTY)
        minimum, maximum = cls.LENGTH_LIMITS[field]
        if len(cleaned) < minimum:
            raise AppException(DeviceErrorCode.AIRCON_PROFILE_FIELD_TOO_SHORT)
        if len(cleaned) > maximum:
            raise AppException(DeviceErrorCode.AIRCON_PROFILE_FIELD_TOO_LONG)
        return cleaned

    @classmethod
    def _clean_optional(cls, field: str, value: str | None) -> str | None:
        """비울 수 있는 입력을 다듬는다. 공백뿐이면 "모름"으로 읽는다.

        프론트가 `trim() || null` 로 보내는 것과 뜻을 맞춘다.

        Raises:
            AppException: 문자열이 아니면 AIRCON_PROFILE_FIELD_EMPTY,
                상한을 넘으면 …_TOO_LONG.
        """
        if value is None:
            return None
        if not isinstance(value, str):
            raise AppException(DeviceErrorCode.AIRCON_PROFILE_FIELD_EMPTY)
        cleaned = value.strip()
        if not cleaned:
            return None
        if len(cleaned) > cls.LENGTH_LIMITS[field][1]:
            raise AppException(DeviceErrorCode.AIRCON_PROFILE_FIELD_TOO_LONG)
        return cleaned
