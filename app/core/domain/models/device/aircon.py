"""domain/models — device 도메인의 엔티티: Aircon.

매장에 설치된 에어컨 유닛. 식별자로 추적되고 가동 상태가 전이하므로 엔티티다.

⚠️ **이 타입은 지금 DTO 없이 응답으로 나간다**(`dashboard_router.py:596·669·759` 의
`AirconWithNodesView` 안에). 필드를 더하는 것은 안전하지만 이름 변경·삭제는 API 파괴다(격자 §2).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, ClassVar, Final, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from uuid6 import uuid7

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.enums.aircon_status import AirconStatus


# "이번에 안 바꿈" 표식. `None` 은 "비우기"라는 다른 뜻으로 이미 쓰이므로 둘을 가를 값이
# 하나 더 필요하다 — PATCH 의 omitted ↔ explicit-null 구분이 그대로 여기 온다.
# 호출부(저장소·유스케이스)가 "안 바꿈"을 표현하려면 이 값을 쓸 수 있어야 해서 공개한다.
UNSET: Final[Any] = object()


class Aircon(BaseModel):
    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다.
    # 🔴 이 타입은 상태를 대입으로 바꾼다(`change_profile` 의 `setattr`) — 끄면 그 대입이
    #    검증을 건너뛰어, UUID 자리에 문자열이 앉은 채 응답으로 나간다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    # ── 무엇을 바꿀 수 있는지 ──────────────────────────────────────────────
    #
    # 🔴 **정본은 아래 `change_profile` 의 시그니처다.** 목록을 따로 들면 그 목록만 읽고
    # 이 타입을 우회할 수 있다 — `Store`·`Member` 는 그래서 같은 튜플을 이미 걷었다.
    #
    # ⚠️ 아직 못 걷는 이유는 **읽는 곳이 둘**이고 둘 다 엔티티를 안 거치기 때문이다.
    # 걷는 시점도 서로 다르다:
    #   MUTABLE_FIELDS       저장소가 UPDATE SET 컬럼을 고르는 데 쓴다
    #                        → 저장소가 `change_profile` 을 거치게 되면 걷는다
    #   NON_CLEARABLE_FIELDS **인바운드 DTO** 가 explicit-null 을 거르는 데 쓴다
    #                        → 저장소 배선과 무관하다. 그 검사를 엔티티에 맡기면
    #                          응답이 422 에서 400 으로 바뀌므로 계약 변경으로 따로 다룬다
    # (좌표를 라인번호로 적지 않는다 — `Aircon.MUTABLE_FIELDS` 를 grep 하면 나온다.)
    MUTABLE_FIELDS: ClassVar[tuple[str, ...]] = ("name", "brand", "model", "install_location")
    NON_CLEARABLE_FIELDS: ClassVar[tuple[str, ...]] = ("name", "brand")

    # 사용자 입력 필드의 길이 상한 — 무엇이 얼마나 길 수 있는지의 단일 진실원.
    #
    # 🔴 **필드 제약이 아니라 쓰기 경로 검사다.** 필드에 `max_length` 를 걸면 저장소 복원
    # 경로에도 걸려, 상한을 넘는 옛 행이 하나라도 있으면 그 에어컨 조회가 통째로 터진다.
    #
    # **최소는 두지 않는다.** 이름이 1자인 에어컨이 프로덕션에 실제로 있다
    # (2026-07-30 실측 — 이름 1~12자·브랜드 ≤7자로 상한에는 한참 못 미친다).
    # 빈 값은 `AIRCON_PROFILE_FIELD_EMPTY` 가 따로 막는다.
    MAX_LENGTHS: ClassVar[dict[str, int]] = {
        "name": 100,
        "brand": 100,
        "model": 200,
        "install_location": 200,
    }

    # 프로토콜 이름 → IRremoteESP8266 `decode_type_t` 값.
    # 허브 펌웨어 `handleSetProtocol` 이 payload 의 `decode_type` 숫자를 소비한다 —
    # 이름은 사람이 읽는 것이고 숫자가 실제로 나가는 값이다.
    #
    # 🔴 **이 목록을 아무도 안 걸고 있었다.** 채널(DTO)에도 도메인에도 검사가 없어서
    # 프로덕션에 `TCL112AC123231312123` 이 저장돼 있다(2026-07-30 실측, 1행).
    # 허브가 모르는 decode_type 을 받으면 오작동한다.
    PROTOCOL_DECODE_TYPES: ClassVar[dict[str, int]] = {
        "TCL112AC": 57,
        "SAMSUNG_AC": 46,
        "LG": 10,
        "LG2": 51,
        "DAIKIN": 16,
        "COOLIX": 15,
        "HAIER_AC": 38,
        "MITSUBISHI_AC": 20,
        "GREE": 24,
    }

    id: UUID
    store_id: UUID
    name: str
    brand: str
    protocol: str
    model: Optional[str] = None
    rated_kw: Optional[Decimal] = (
        None  # 정격 냉방출력(kW). 금전 정밀도가 아니라도 반올림 오차 회피 위해 Decimal
    )
    install_location: Optional[str] = None
    # 신규 에어컨 초기 상태의 단일 진실원 — insert_aircon(어댑터)이 이 default를 참조한다.
    status: AirconStatus = AirconStatus.ACTIVE  # 신규 에어컨은 바로 가동 대상 — 기본 ACTIVE
    created_at: datetime
    updated_at: datetime

    # ── 값 규칙 ───────────────────────────────────────────────────────────

    @classmethod
    def _clean(cls, field: str, value: str) -> str:
        """필수 입력 한 조각을 다듬고 검사한다 — 생성·수정이 같은 규칙을 쓰게 하는 자리.

        공백을 먼저 다듬은 뒤 길이를 잰다. 앞뒤 공백 때문에 상한을 넘는 것은 사용자
        잘못이 아니기 때문이다.

        Args:
            field: 필드 이름. 상한을 고르는 데 쓴다.
            value: 사용자가 준 값.
        Returns:
            앞뒤 공백을 다듬은 값.
        Raises:
            AppException: 공백뿐이면 DeviceErrorCode.AIRCON_PROFILE_FIELD_EMPTY,
                상한을 넘으면 AIRCON_PROFILE_FIELD_TOO_LONG.
        """
        cleaned = (value or "").strip()
        if not cleaned:
            raise AppException(DeviceErrorCode.AIRCON_PROFILE_FIELD_EMPTY)
        if len(cleaned) > cls.MAX_LENGTHS[field]:
            raise AppException(DeviceErrorCode.AIRCON_PROFILE_FIELD_TOO_LONG)
        return cleaned

    @classmethod
    def _clean_optional(cls, field: str, value: str | None) -> str | None:
        """비울 수 있는 입력 한 조각을 다듬는다. **공백뿐이면 "모름"으로 읽는다.**

        프론트가 `trim() || null` 로 보내는 것과 뜻을 맞춘다 — 사용자가 지우고 저장한
        것과 애초에 안 채운 것이 같은 결과여야 한다.
        """
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if len(cleaned) > cls.MAX_LENGTHS[field]:
            raise AppException(DeviceErrorCode.AIRCON_PROFILE_FIELD_TOO_LONG)
        return cleaned

    @classmethod
    def ensure_protocol(cls, protocol: str) -> str:
        """지원하는 프로토콜인지 확인하고 그대로 돌려준다.

        Raises:
            AppException: 목록 밖이면 DeviceErrorCode.UNSUPPORTED_PROTOCOL.
        """
        if protocol not in cls.PROTOCOL_DECODE_TYPES:
            raise AppException(DeviceErrorCode.UNSUPPORTED_PROTOCOL)
        return protocol

    @classmethod
    def decode_type_for(cls, protocol: str) -> int:
        """허브 펌웨어가 실제로 소비하는 숫자를 낸다.

        Raises:
            AppException: 모르는 프로토콜이면 DeviceErrorCode.UNSUPPORTED_PROTOCOL —
                모르는 값을 0 이나 기본값으로 흘려보내면 허브가 엉뚱한 신호를 쏜다.
        """
        return cls.PROTOCOL_DECODE_TYPES[cls.ensure_protocol(protocol)]

    def supports_protocol(self) -> bool:
        """제 프로토콜을 우리가 다룰 수 있나.

        이미 저장된 목록 밖 값(실측 1행)을 읽을 때 쓴다 — 조회를 터뜨리지 않고
        "다룰 수 없다"고 답한다.
        """
        return self.protocol in self.PROTOCOL_DECODE_TYPES

    # ── 생성 ──────────────────────────────────────────────────────────────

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
        """에어컨을 등록한다. **바로 가동 대상으로 태어난다.**

        값 규칙은 `change_profile` 과 같은 자리를 쓴다 — 생성 경로만 느슨하면 규칙을
        어긴 에어컨이 태어나고, 그 뒤 수정하려 할 때마다 걸린다.

        식별자는 여기서 만든다 — 내부 PK 라 밖에서 정해 줄 이유가 없다.

        ⚠️ 매장이 실재하는지는 여기서 묻지 않는다(조회가 필요하므로 도메인 서비스 몫).
        같은 매장 안에서 이름이 겹치는지도 마찬가지다(여러 행 — `uq_aircons_store_id_name`).

        Args:
            store_id: 설치 매장.
            name: 사람이 부르는 이름(예: 홀, 주방).
            brand: 제조사.
            protocol: IR 프로토콜. 지원 목록 안이어야 한다.
            rated_kw: 정격 냉방출력. 양수여야 한다.
            now: 등록 시각.
            model: 모델명. 모르면 생략한다.
            install_location: 설치 위치. 모르면 생략한다.
        Returns:
            가동 대상인 새 에어컨.
        Raises:
            AppException: 이름·브랜드가 공백뿐이면 AIRCON_PROFILE_FIELD_EMPTY,
                상한을 넘으면 AIRCON_PROFILE_FIELD_TOO_LONG,
                프로토콜이 목록 밖이면 UNSUPPORTED_PROTOCOL,
                정격출력이 0 이하면 AIRCON_RATED_KW_INVALID.
        """
        if rated_kw is not None and rated_kw <= 0:
            raise AppException(DeviceErrorCode.AIRCON_RATED_KW_INVALID)

        return cls(
            id=uuid7(),
            store_id=store_id,
            name=cls._clean("name", name),
            brand=cls._clean("brand", brand),
            protocol=cls.ensure_protocol(protocol),
            rated_kw=rated_kw,
            model=cls._clean_optional("model", model),
            install_location=cls._clean_optional("install_location", install_location),
            status=AirconStatus.ACTIVE,
            created_at=now,
            updated_at=now,
        )

    # ── 기본정보 수정 — 무엇을 바꿀 수 있는지는 시그니처가 말한다 ──────────

    def change_profile(
        self,
        *,
        name: Any = UNSET,
        brand: Any = UNSET,
        model: Any = UNSET,
        install_location: Any = UNSET,
        now: datetime,
    ) -> None:
        """에어컨 기본정보를 바꾼다. **여기 없는 필드는 이 경로로 못 바꾼다.**

        상태(`status`)·프로토콜·정격출력이 파라미터에 없는 것이 곧 규칙이다 — 앞의 것은
        생애주기 전이라 부분수정과 섞지 않고, 뒤의 둘은 바꾸면 제어 신호 자체가 달라져
        재설치에 준하는 변경이다.

        **`UNSET` 과 `None` 은 다른 뜻이다.** 생략(`UNSET`)은 "이번에 안 바꿈", `None` 은
        "비우기"다. 이름·브랜드는 에어컨을 식별하는 최소 정보라 비울 수 없고,
        모델·설치위치는 비울 수 있다(공백뿐인 문자열도 비우기로 읽는다).

        Args:
            name: 새 이름. 생략하면 안 바꾼다. 비울 수 없다.
            brand: 새 제조사. 생략하면 안 바꾼다. 비울 수 없다.
            model: 새 모델명. 생략하면 안 바꾸고, `None` 이면 비운다.
            install_location: 새 설치 위치. 생략하면 안 바꾸고, `None` 이면 비운다.
            now: 수정 시각.
        Raises:
            AppException: 이름·브랜드를 비우려 하거나 공백뿐이면
                AIRCON_PROFILE_FIELD_EMPTY, 상한을 넘으면 AIRCON_PROFILE_FIELD_TOO_LONG,
                바뀌는 것이 하나도 없으면 AIRCON_PROFILE_NOT_CHANGED.
        """
        changed: dict[str, str | None] = {}

        for field, value in (("name", name), ("brand", brand)):
            if value is UNSET:
                continue
            if value is None:
                raise AppException(DeviceErrorCode.AIRCON_PROFILE_FIELD_EMPTY)
            cleaned = self._clean(field, value)
            if cleaned != getattr(self, field):
                changed[field] = cleaned

        for field, value in (("model", model), ("install_location", install_location)):
            if value is UNSET:
                continue
            cleaned = self._clean_optional(field, value)
            if cleaned != getattr(self, field):
                changed[field] = cleaned

        if not changed:
            raise AppException(DeviceErrorCode.AIRCON_PROFILE_NOT_CHANGED)

        for field, value in changed.items():
            setattr(self, field, value)
        self.updated_at = now

    # ── 상태 판정 ─────────────────────────────────────────────────────────

    def is_operable(self) -> bool:
        """가동 대상인가.

        `.status == "ACTIVE"` 리터럴이 저장소 세 곳에 흩어져 있던 정의다(격자 §4) —
        "가동 대상"이 무엇인지는 에어컨 자신이 말해야 한다.
        """
        return self.status is AirconStatus.ACTIVE
