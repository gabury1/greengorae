"""domain · Entity — 에어컨.

매장에 설치된 에어컨 유닛. 식별자로 추적되고 가동 상태가 전이하므로 엔티티다.

주의사항:
  ⚠️ **이 타입은 지금 DTO 없이 응답으로 나간다** — `dashboard_router` 에서 `Aircon` 을
     품은 `AirconWithNodesView` 를 그대로 싣는 핸들러들이 그 자리다(에어컨 상세·목록,
     허브 상세). 필드를 **더하는 것**은 안전하지만 이름 변경·삭제는 그대로 API 파괴다(격자 §2).
  ⚠️ **짝** — 길이 상한(`LENGTH_LIMITS`)은 저장 컬럼이 `text` 라 DB 쪽 짝이 없다.
     이 코드를 우회한 쓰기는 여전히 상한 밖 값을 넣을 수 있다. 배선 전환 뒤 마이그레이션으로 맞춘다.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import ClassVar, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from uuid6 import uuid7

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.enums.aircon_status import AirconStatus


class Aircon(BaseModel):
    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다.
    # 🔴 이 타입은 상태를 대입으로 바꾼다(`change_profile` 의 `setattr`) — 끄면 그 대입이
    #    검증을 건너뛰어, 타입이 어긋난 값이 그대로 앉은 채 응답으로 나간다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    # ── 무엇을 바꿀 수 있는지 ──────────────────────────────────────────────
    #
    # 🔴 **정본은 아래 `change_*` 메서드의 시그니처다.** 목록을 따로 들면 그 목록만 읽고
    # 이 타입을 우회할 수 있다 — `Store`·`Member` 는 그래서 같은 튜플을 이미 걷었다.
    #
    # ⚠️ 아직 못 걷는 이유는 **읽는 곳이 둘**이고 둘 다 엔티티를 안 거치기 때문이다.
    # 걷는 시점도 서로 다르다:
    #   MUTABLE_FIELDS       저장소가 UPDATE SET 컬럼을 고르는 데 쓴다
    #                        → 저장소가 `change_*` 를 거치게 되면 걷는다
    #   NON_CLEARABLE_FIELDS **인바운드 DTO** 가 explicit-null 을 거르는 데 쓴다
    #                        → 저장소 배선과 무관하다. 그 검사를 엔티티에 맡기면
    #                          응답이 422 에서 400 으로 바뀌므로 계약 변경으로 따로 다룬다
    # (좌표를 라인번호로 적지 않는다 — 두 이름을 grep 하면 나온다.)
    MUTABLE_FIELDS: ClassVar[tuple[str, ...]] = ("name", "brand", "model", "install_location")
    NON_CLEARABLE_FIELDS: ClassVar[tuple[str, ...]] = ("name", "brand")

    # 사용자 입력 필드의 길이 범위 (최소, 최대) — 무엇이 얼마나 길 수 있는지의 단일 진실원.
    #
    # 🔴 **필드 제약이 아니라 쓰기 경로 검사다.** 필드에 `max_length` 를 걸면 저장소 복원
    # 경로에도 걸려, 상한을 넘는 옛 행이 하나라도 있으면 그 에어컨 조회가 통째로 터진다.
    #
    # 최소를 1 로 두는 이유: 이름이 1자인 에어컨이 프로덕션에 실제로 있다("A" 같은 임시 이름).
    # 막아서 얻는 것보다 정상 입력을 막아 잃는 것이 크고, 빈 값은 `…FIELD_EMPTY` 가 따로 막는다.
    #
    # (2026-07-30 프로덕션 실측: 에어컨 8대의 이름 1~12자·브랜드 2~7자·모델 ≤11자·
    #  설치위치 ≤9자로 상한에 한참 못 미친다. 다시 재려면
    #  `SELECT max(length(name)), max(length(brand)) FROM aircons;`)
    LENGTH_LIMITS: ClassVar[dict[str, tuple[int, int]]] = {
        "name": (1, 100),
        "brand": (1, 100),
        "model": (1, 200),
        "install_location": (1, 200),
    }

    # 정격 냉방출력이 들어갈 수 있는 범위. 저장 컬럼이 `numeric(10, 2)` 이고
    # `ck_aircons_rated_kw` 가 `rated_kw > 0` 을 요구한다.
    #
    # 🔴 **CHECK 는 반올림 *뒤* 값에 걸린다.** `0.004` 는 파이썬에서 양수지만 저장되며
    # `0.00` 으로 반올림돼 CHECK 를 위반한다 — 그래서 상한·하한을 소수 둘째 자리 기준으로
    # 잡는다. 위쪽은 `10^8` 이상이 numeric field overflow 라 그 직전까지다.
    # (2026-07-30 실측: 저장된 값이 2.50~14.50 이라 이 범위는 여유롭다.)
    RATED_KW_LIMITS: ClassVar[tuple[Decimal, Decimal]] = (
        Decimal("0.01"),
        Decimal("99999999.99"),
    )

    # 프로토콜 이름 → IRremoteESP8266 `decode_type_t` 값.
    # 허브 펌웨어 `handleSetProtocol` 이 payload 의 `decode_type` 숫자를 소비한다 —
    # 이름은 사람이 읽는 것이고 숫자가 실제로 나가는 값이다.
    #
    # 🔴 **저장 경로(생성·수정)에는 이 검사가 없었다.** 커맨드 경로(`node_config_service`)
    # 에는 있었고, 없던 것은 에어컨을 저장하는 쪽뿐이다 — 그래서 프로덕션에
    # `TCL112AC123231312123` 이 저장돼 있다(2026-07-30 실측, 1행). 허브가 모르는
    # decode_type 을 받으면 오작동한다.
    #
    # ⚠️ **어휘를 `enums/` 로 뽑지 않은 이유**: 뽑으면 `protocol` 필드를 그 Enum 으로
    # 조이고 싶어지는데, 위 실측 1행이 그 순간 조회 불가가 된다(Vo.md §7 — 규칙을 조이기
    # 전에 저장된 값을 확인한다). 필드는 `str` 로 두고 어휘만 뽑는 선택지도 있으나,
    # 이름↔숫자 매핑이 본체라 어휘만 떼면 두 곳을 함께 고쳐야 한다. 그 쓰레기 행을
    # 정리한 뒤 `enums/aircon_protocol.py` 로 옮기는 것이 다음 자리다.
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
        """에어컨을 등록한다. **바로 가동 대상으로 태어난다.**

        값 규칙은 `change_*` 와 같은 자리를 쓴다 — 생성 경로만 느슨하면 규칙을 어긴
        에어컨이 태어나고, 그 뒤 수정하려 할 때마다 걸린다.

        식별자는 여기서 만든다 — 내부 PK 라 밖에서 정해 줄 이유가 없다.

        ⚠️ 매장이 실재하는지는 여기서 묻지 않는다(조회가 필요하므로 도메인 서비스 몫).
        같은 매장 안에서 이름이 겹치는지도 마찬가지다(여러 행 — `uq_aircons_store_id_name`).

        Args:
            store_id: 설치 매장.
            name: 사람이 부르는 이름(예: 홀, 주방).
            brand: 제조사.
            protocol: IR 프로토콜. 지원 목록 안이어야 한다.
            rated_kw: 정격 냉방출력. 저장 가능한 범위여야 한다.
            now: 등록 시각.
            model: 모델명. 모르면 생략한다.
            install_location: 설치 위치. 모르면 생략한다.
        Returns:
            가동 대상인 새 에어컨.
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

    # ── 질문 — 이 에어컨에게 무엇을 물을 수 있나 ───────────────────────────

    def is_operable(self) -> bool:
        """가동 대상인가.

        `.status == "ACTIVE"` 리터럴이 흩어져 있던 정의다(격자 §4). ⚠️ 그 자리들은
        전부 SQL WHERE 절이라 **이 메서드로 대체할 수 없다** — 엔티티를 세우기 전에
        거르는 조회들이다. 여기 두는 것은 "가동 대상"이 무엇인지를 에어컨이 말하게 하고,
        파이썬 쪽 판정이 생길 때 갈 자리를 마련해 두는 것이다.
        """
        return self.status is AirconStatus.ACTIVE

    def supports_protocol(self) -> bool:
        """제 프로토콜을 우리가 다룰 수 있나.

        이미 저장된 목록 밖 값(실측 1행)을 읽을 때 쓴다 — 조회를 터뜨리지 않고
        "다룰 수 없다"고 답한다.
        """
        return self.protocol in self.PROTOCOL_DECODE_TYPES

    # ── 상태 변경 — 무엇을 바꿀 수 있는지는 시그니처가 말한다 ──────────────
    #
    # 🔴 **`None` 의 뜻이 다른 필드는 메서드를 가른다.** `Store` 가 같은 이유로
    # `change_profile`(None = 안 바꿈)과 `change_floor_area`(None = 모름으로 되돌림)를
    # 갈라 뒀다. 한 메서드에 몰고 센티널로 구분하는 방법도 있지만, 그러면 네 인자의 타입이
    # 전부 `Any` 가 되어 "시그니처가 계약을 말한다"가 거짓이 된다.
    #
    # ⚠️ 그 대신 **한 요청이 여러 메서드로 갈린다.** 네 필드가 한 PATCH 로 함께 오므로,
    # 부르는 쪽이 각각을 호출하고 "하나라도 바뀌었나"를 세야 한다 —
    # `postgres_admin_member_repository` 가 `touched` 플래그로 하는 것이 그 모양이다.

    def change_profile(
        self,
        *,
        name: str | None = None,
        brand: str | None = None,
        now: datetime,
    ) -> None:
        """이름·제조사를 바꾼다. **비울 수 없다.**

        `None` 은 "비우기"가 아니라 "이번에 안 바꿈"이다. 둘은 에어컨을 식별하는 최소
        정보라 비는 상태를 허용하지 않는다. 비울 수 있는 필드는 `change_model` ·
        `change_install_location` 으로 갈라 뒀다.

        Args:
            name: 새 이름. 생략하면 안 바꾼다.
            brand: 새 제조사. 생략하면 안 바꾼다.
            now: 수정 시각.
        Raises:
            AppException: 준 값이 공백뿐이면 AIRCON_PROFILE_FIELD_EMPTY,
                상한을 넘으면 AIRCON_PROFILE_FIELD_TOO_LONG,
                바뀌는 것이 하나도 없으면 AIRCON_PROFILE_NOT_CHANGED.
        """
        changed: dict[str, str] = {}
        for field, value in (("name", name), ("brand", brand)):
            if value is None:
                continue
            cleaned = self._clean(field, value)
            if cleaned != getattr(self, field):
                changed[field] = cleaned

        if not changed:
            raise AppException(DeviceErrorCode.AIRCON_PROFILE_NOT_CHANGED)

        for field, value in changed.items():
            setattr(self, field, value)
        self.updated_at = now

    def change_model(self, model: str | None, *, now: datetime) -> None:
        """모델명을 바꾼다. **비울 수 있다.**

        `change_profile` 과 갈라 둔 이유는 `None` 의 뜻이 반대이기 때문이다 — 거기서는
        "안 바꿈"이지만 여기서는 "모름으로 되돌림"이다. 모델명은 설치 시점에 모를 수 있어
        비어 있는 것이 정상 상태다. 공백뿐인 문자열도 같은 뜻으로 읽는다.

        Args:
            model: 새 모델명. `None` 이면 "모름"으로 비운다.
            now: 수정 시각.
        Raises:
            AppException: 상한을 넘으면 AIRCON_PROFILE_FIELD_TOO_LONG,
                값이 지금과 같으면 AIRCON_PROFILE_NOT_CHANGED.
        """
        cleaned = self._clean_optional("model", model)
        if cleaned == self.model:
            raise AppException(DeviceErrorCode.AIRCON_PROFILE_NOT_CHANGED)
        self.model = cleaned
        self.updated_at = now

    def change_install_location(self, location: str | None, *, now: datetime) -> None:
        """설치 위치를 바꾼다. **비울 수 있다**(`change_model` 과 같은 근거).

        Args:
            location: 새 설치 위치. `None` 이면 "모름"으로 비운다.
            now: 수정 시각.
        Raises:
            AppException: 상한을 넘으면 AIRCON_PROFILE_FIELD_TOO_LONG,
                값이 지금과 같으면 AIRCON_PROFILE_NOT_CHANGED.
        """
        cleaned = self._clean_optional("install_location", location)
        if cleaned == self.install_location:
            raise AppException(DeviceErrorCode.AIRCON_PROFILE_NOT_CHANGED)
        self.install_location = cleaned
        self.updated_at = now

    # ── 값 규칙 — 인스턴스가 없어도 물을 수 있다 ───────────────────────────
    #
    # 설정 명령을 만드는 쪽은 값만 들고 있고 에어컨을 조회하지 않는다 — 그래서
    # 클래스 메서드다(`Store._clean`·`Member._clean_name` 이 같은 모양이다).

    @classmethod
    def ensure_rated_kw(cls, rated_kw: Decimal) -> Decimal:
        """정격 냉방출력이 저장 가능한 범위인지 확인하고 그대로 돌려준다.

        `> 0` 이 아니라 범위로 재는 이유는 저장 컬럼이 `numeric(10, 2)` 이기 때문이다 —
        `0.004` 는 파이썬에서 양수지만 저장되며 `0.00` 으로 반올림돼 CHECK 를 위반한다.

        Args:
            rated_kw: 정격 냉방출력(kW).
        Returns:
            같은 값. 통과했다는 사실만 알린다.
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

        Args:
            protocol: 프로토콜 이름.
        Returns:
            같은 값.
        Raises:
            AppException: 목록 밖이면 DeviceErrorCode.UNSUPPORTED_PROTOCOL.
        """
        if protocol not in cls.PROTOCOL_DECODE_TYPES:
            raise AppException(DeviceErrorCode.UNSUPPORTED_PROTOCOL)
        return protocol

    @classmethod
    def decode_type_for(cls, protocol: str) -> int:
        """허브 펌웨어가 실제로 소비하는 숫자를 낸다.

        Args:
            protocol: 프로토콜 이름.
        Returns:
            IRremoteESP8266 `decode_type_t` 값.
        Raises:
            AppException: 모르는 프로토콜이면 DeviceErrorCode.UNSUPPORTED_PROTOCOL —
                모르는 값을 0 이나 기본값으로 흘려보내면 허브가 엉뚱한 신호를 쏜다.
        """
        return cls.PROTOCOL_DECODE_TYPES[cls.ensure_protocol(protocol)]

    # ── 내부 — 생성과 수정이 같은 규칙을 쓰게 하는 자리 ────────────────────

    @classmethod
    def _clean(cls, field: str, value: str) -> str:
        """필수 입력 한 조각을 다듬고 검사한다 — 생성·수정이 같은 규칙을 쓰게 하는 자리.

        공백을 먼저 다듬은 뒤 길이를 잰다. 앞뒤 공백 때문에 상한을 넘는 것은 사용자
        잘못이 아니기 때문이다.

        Args:
            field: 필드 이름. 길이 범위를 고르는 데 쓴다.
            value: 사용자가 준 값. 문자열이 아니면 빈 값으로 본다.
        Returns:
            앞뒤 공백을 다듬은 값.
        Raises:
            AppException: 공백뿐이거나 문자열이 아니면
                DeviceErrorCode.AIRCON_PROFILE_FIELD_EMPTY,
                범위를 벗어나면 AIRCON_PROFILE_FIELD_TOO_SHORT / …_TOO_LONG.
        """
        # 문자열이 아닌 값을 받으면 `.strip()` 이 AttributeError(500) 를 낸다 — 업무 실패는
        # 업무 에러로 나가야 하므로 빈 값과 같이 다룬다.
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
        """비울 수 있는 입력 한 조각을 다듬는다. **공백뿐이면 "모름"으로 읽는다.**

        프론트가 `trim() || null` 로 보내는 것과 뜻을 맞춘다 — 사용자가 지우고 저장한
        것과 애초에 안 채운 것이 같은 결과여야 한다.

        Args:
            field: 필드 이름. 길이 범위를 고르는 데 쓴다.
            value: 사용자가 준 값. `None` 이거나 공백뿐이면 "모름"이다.
        Returns:
            다듬은 값, 또는 비었으면 `None`.
        Raises:
            AppException: 문자열이 아니면 DeviceErrorCode.AIRCON_PROFILE_FIELD_EMPTY,
                상한을 넘으면 AIRCON_PROFILE_FIELD_TOO_LONG.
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
