"""domain · Entity — 기기 대장 한 줄.

**"대장" 은 장부(ledger)다 — 우두머리가 아니다.** 이 도메인엔 진짜 우두머리(허브)가 있어
오독되기 쉬워 여기 못박는다. 재산 대장·토지 대장의 그 대장이고, 실체는 `devices` 테이블이다.
코드 전반이 이 뜻으로 쓰므로 정의는 여기 하나다.

    대장    `devices`           물건이 있다는 사실 — MAC · 종류 · 시리얼 · 폐기
    배치 줄  `hubs` · `nodes`    그 물건이 지금 어느 매장 어느 허브에 붙어 있나

**물건 하나**를 추적한다. 창고에 있든 매장에 붙어 있든, 같은 하드웨어면 같은 줄이다. 배치
(`hubs`·`nodes`)는 붙었다 떨어졌다 하지만 물건은 그 사이에도 살아 있으므로 엔티티다 —
매장을 옮겨도, 에어컨 페어링을 끊어도 이 줄은 그대로다.

- **PK 가 자연키(MAC)다 — 이 레포에서 uuid7 채번을 안 하는 첫 엔티티다.** 그래서 다른
  엔티티가 다 가진 `provision()` 류 팩토리가 여기엔 **없다**(그 자리 설명은 아래 클래스
  docstring). 없는 것이 누락이 아니라 결정이다.
- 상태는 보유 중(`retired_at is None`) ↔ 폐기(`retired_at` 이 찍힘) 두 방향이다. 되돌림
  (`restore`)이 값을 지우는 것뿐이라 전이라 부르기 애매하지만, 그 지움도 시각을 받아야
  하고 멱등이라야 해서 여기 함께 둔다 — 응용층이 `retired_at = None` 을 직접 대입하면
  `updated_at` 을 같이 미는 것을 잊는 날이 온다.
- **값 제약은 품은 값이 진다** — `mac_address` 는 `MacAddress`(표기 정규화·거부),
  `device_type` 은 `DeviceType`(어휘). 이 타입이 직접 재는 것은 없다.
- 길이 상한을 필드 제약이 아니라 상수로만 두는 이유는 `MAX_LENGTHS` 주석에 있다.
- 저장 매핑과 짝이다 — `devices` 의 CHECK 가 `DeviceType` 과 같은 목록을 들고,
  `retired_at` 은 같은 이름의 nullable 컬럼이다.
- NOTE **`firmware_version` 이 이 레포에서 세 번째 벌이다**(`Hub` · `Node` · 여기). 걷지 않고
  두는 것은 앞의 둘을 건드리면 유즈케이스 열여덟이 함께 흔들리기 때문이다. **정본은 이쪽**
  이고, 값 체계가 서면 값객체로 올린다(설계 결정 D3).
"""

from __future__ import annotations

from datetime import datetime
from typing import ClassVar, Optional

from pydantic import BaseModel, ConfigDict

from app.common.error import AppException, DeviceErrorCode
from app.common.partial_update import NOT_SENT
from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.domain.models.device.values.mac_address import MacAddress

# 용도 전환이 오갈 수 있는 어휘. 허브가 여기 없는 것이 이 상수의 요점이다 —
# `hubs`/`nodes` 는 테이블이 다르고 `hubs.device_kind` 가 `'HUB'` 상수 생성 컬럼이라
# UPDATE 로 옮길 수 없다(설계 제약 C6). 허브가 되거나 허브를 그만두는 길은 삭제 후
# 재등록뿐이다.
_CONVERTIBLE_TYPES: frozenset[DeviceType] = frozenset({DeviceType.SENSOR_NODE, DeviceType.IR_NODE})


class Device(BaseModel):
    """기기 대장 한 줄 — MAC 으로 식별되는 물건 하나.

    **팩토리가 없다.** 이 레포의 다른 엔티티는 전부 `provision`/`register` 안에서 `uuid7()`
    로 식별자를 채번하는데(Entity 부품 §4-2 *"식별자는 자기가 만든다"*), 이 타입의 PK 는
    하드웨어가 이미 정해 들고 나온 **MAC 이라는 자연키**다. 만들 것이 없으므로 팩토리도
    없고, 대장 등록은 생성자로 직접 세운다.

    §4-2 의 예외 조항이 그대로 걸린다 — *"밖과 같아야 하는 값은 받는다."* MAC 은 우리가
    아는 값이 아니라 기기·MQTT 토픽·`hubs`/`nodes` 의 FK 가 같이 보는 값이고, 여기서
    지어내면 그 어느 쪽과도 안 맞는다. 대신 표기가 흔들리면 자연키가 갈리므로 거부는
    `MacAddress` 가 진다.
    """

    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다.
    # 이 타입은 상태를 대입으로 바꾼다(`retire`) — 끄면 그 대입이 검증을 건너뛰어,
    # 시각 자리에 문자열이 앉은 채 저장으로 나간다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    # 사람이 손으로 적는 메모성 필드의 길이 상한.
    #
    # **필드 제약이 아니라 상한 상수다.** 필드에 `max_length` 를 걸면 저장소 복원 경로에도
    # 걸려, 상한 밖 옛 행 하나가 그 기기 조회를 통째로 터뜨린다(`Aircon.LENGTH_LIMITS` 가
    # 같은 이유로 같은 모양이다). 새로 들어오는 값을 재는 것은 쓰기 경로의 몫이고, 그때
    # 이 상수를 쓴다.
    #
    # 하한이 없는 것도 결정이다 — 둘 다 nullable 메모라 "이만큼은 써야 한다"가 성립하지
    # 않는다. 안 채우는 것이 정상 상태다.
    #
    # 값의 근거: `model` 은 제조사 모델명 한 줄이라 100 이면 남는다(가장 긴 실물 표기가
    # 20자 남짓). `note` 는 *"창고 3번 선반 · 2026-08 회수"* 같은 짧은 메모를 담자는 것이지
    # 자유 문서가 아니라 500 에서 끊는다 — 여기가 길어지면 그건 작업지시(`work_orders`)에
    # 적을 내용이다.
    MAX_LENGTHS: ClassVar[dict[str, int]] = {"model": 100, "note": 500}

    mac_address: MacAddress
    device_type: DeviceType
    serial_no: Optional[str] = None  # 제조 일련번호. UNIQUE 지만 지금 값이 있는 행이 0이다
    model: Optional[str] = None
    firmware_version: Optional[str] = None  # 사람이 적는다. 기기가 보고로 올리지 않는다
    note: Optional[str] = None
    retired_at: Optional[datetime] = None  # None = 보유 중
    created_at: datetime
    updated_at: datetime

    # ── 상태 판정 ─────────────────────────────────────────────────────────

    def is_retired(self) -> bool:
        """폐기된 물건인가. 판정의 정본은 모듈 함수 `is_retired_state` 다."""
        return is_retired_state(self.retired_at)

    def can_retire(self) -> bool:
        """폐기로 갈 수 있나 — 아직 안 폐기된 것만이다.

        판정만 하고 전이는 하지 않는다. `retire()` 가 이것을 물어 무동작을 가른다.

        여기서 지지 않는 것: **배치 줄이 남아 있는가**. 그건 다른 테이블을 읽어야 답이
        나와서 한 인스턴스로 못 판정한다 — 응용층이 저장소에 물어 409 로 막는다.
        """
        return not self.is_retired()

    def can_change_type(self, device_type: DeviceType) -> bool:
        """그 종류로 전환할 수 있나 — 센서 ↔ IR 만이다.

        판정만 하고 전이는 하지 않는다. `change_type()` 이 이것을 물어 거절을 가른다.

        **응용층이 순서를 가르려고 이걸 쓴다.** 허브 전환 불가는 **영구 사실**이고 배치돼
        있음은 **해제 가능한 조건**이라, 배치된 허브에 *"배치를 해제하세요"* 를 먼저 주면
        해제한 뒤에도 막히는 안내가 된다. 그래서 응용층이 이걸 먼저 묻는데, 그 판정을
        거기서 다시 적으면(`in {SENSOR, IR}`) 어휘가 두 벌이 된다.

        여기서 지지 않는 것: **펌웨어를 다시 구웠는가**. 서버 전환은 대장을 맞추는 것뿐이고
        실제 용도는 굽기가 정한다 — 한 인스턴스로 못 보는 사실이다.
        """
        return device_type in _CONVERTIBLE_TYPES and self.device_type in _CONVERTIBLE_TYPES

    # ── 상태 전이 ─────────────────────────────────────────────────────────

    def retire(self, *, now: datetime) -> None:
        """폐기 표시를 찍는다. **멱등이다** — 이미 폐기된 것을 또 폐기해도 조용히 지나간다.

        `Hub.release_from_store` 와 같은 결이다: 거부하면 재시도가 500 이 된다. 폐기는 사람이
        화면에서 누르는 동작이라 더블클릭·새로고침으로 같은 요청이 두 번 오고, 그때 두 번째가
        실패로 보이면 첫 번째가 안 먹은 줄 알고 또 누른다.

        **처음 찍힌 시각을 덮지 않는다** — 두 번째 호출이 `retired_at` 을 갱신하면 언제
        폐기했는지가 조용히 뒤로 밀린다. 멱등의 뜻은 "같은 결과"이지 "다시 실행"이 아니다.

        Args:
            now: 폐기 시각. 실제로 폐기될 때만 `retired_at`·`updated_at` 에 담긴다.
        """
        if not self.can_retire():
            return
        self.retired_at = now
        self.updated_at = now

    def restore(self, *, now: datetime) -> None:
        """폐기 표시를 지운다 — 되돌림. **멱등이다**(`retire` 와 같은 근거).

        **지우는 것은 `retired_at` 하나뿐이다.** 폐기가 배치 줄을 안 건드렸으므로 되살림도
        안 건드린다(설계 결정 Q3) — 그 대칭이 깨지면 "폐기했다 되살렸더니 매장이 사라졌다"
        가 된다.

        Args:
            now: 되살린 시각. 실제로 되살아날 때만 `updated_at` 에 담긴다.
        """
        if not self.is_retired():
            return
        self.retired_at = None
        self.updated_at = now

    # ── 부분 수정 ─────────────────────────────────────────────────────────

    def change(
        self,
        *,
        now: datetime,
        serial_no: str | None = NOT_SENT,
        model: str | None = NOT_SENT,
        firmware_version: str | None = NOT_SENT,
        note: str | None = NOT_SENT,
    ) -> None:
        """PATCH 한 건을 적용한다 — 메모 넷은 **전부 같은 규칙**이다.

        `Aircon.change` 와 모양이 같지만 그쪽이 존재하는 이유(비울 수 있는 필드와 없는
        필드가 섞여 있다)는 여기 없다. 넷 다 nullable 이고 `None` 이 "모름으로 되돌림"이라
        갈래가 하나다 — 그래서 필드별 전용 메서드를 파지 않았다. 갈래가 생기는 날
        (예: `serial_no` 를 한 번 적으면 못 지우게 하는 날) 그때 가른다.

        **인자 이름이 곧 요청 필드명이다** — 호출부가 `**sent` 로 언팩한다. 모르는 키는
        `TypeError` 로 즉시 터지므로 채널 DTO(`extra="forbid"`)가 먼저 막아야 한다.

        NOTE **`device_type` 은 여기 없다.** 그것은 메모 수정이 아니라 용도 전환이고
        (`change_type`), 다른 테이블 한 줄이 함께 움직여야 끝난다.
        NOTE **`mac_address`·`retired_at` 도 없다.** 앞은 PK 이자 배치 줄의 FK 대상이라
        전이 자체가 없고, 뒤는 필드 갱신이 아니라 사건이다(`retire`/`restore`).

        **길이 상한을 여기서 재지 않는다.** 등록 경로(`DeviceRegistrationService.register`)
        도 안 재고 채널 DTO 가 `MAX_LENGTHS` 를 빌려 재는데, 수정만 두 번 재면 같은 규칙이
        두 자리에 생긴다. 정본이 이 클래스의 상수라는 사실은 그대로다.

        Args:
            now: 수정 시각. **실제로 바뀐 값이 있을 때만** `updated_at` 에 담긴다.
            serial_no, model, firmware_version, note: 안 보내면 표식이 남아 건너뛴다.
                `None` 을 보내면 비운다.
        """
        changed = {
            field: value
            for field, value in (
                ("serial_no", serial_no),
                ("model", model),
                ("firmware_version", firmware_version),
                ("note", note),
            )
            if value is not NOT_SENT and value != getattr(self, field)
        }
        # 값이 지금과 같으면 조용한 no-op — `updated_at` 도 안 민다. 안 바뀐 행의 수정
        # 시각이 흐려지면 "언제 바뀐 물건인가"를 못 읽는다(`Aircon.change_profile` 계약).
        if not changed:
            return
        for field, value in changed.items():
            setattr(self, field, value)
        self.updated_at = now

    # ── 용도 전환 ─────────────────────────────────────────────────────────

    def change_type(self, device_type: DeviceType, *, now: datetime) -> None:
        """용도를 바꾼다 — 같은 보드에 펌웨어만 다르게 구우면 센서 ↔ IR 전환이 실제로 있다.

        **이 메서드가 지는 것은 대장 한 줄뿐이다.** 배치 줄(`nodes.node_type`)이 복합 FK 로
        같은 값을 들고 있어 실제 전환은 두 테이블이 한 트랜잭션에서 함께 움직여야 끝나는데,
        그 조율은 트랜잭션을 여는 응용층 몫이고 `nodes` 쪽 전이와 페어링 해제는
        `Node.change_type` 이 진다. 여기서 남의 테이블을 서술하지 않는다.

        **허브가 얽힌 전환은 거부한다.** `hubs`/`nodes` 는 테이블이 다르고 `hubs.device_kind`
        가 `'HUB'` 상수 생성 컬럼이라 UPDATE 로 옮길 수 없다(설계 제약 C6) — 조용히
        `devices` 만 바꾸면 복합 FK 위반이 커밋 시점에 무번역 500 으로 터진다. 그래서
        판정을 엔티티가 미리 진다: 대장 한 줄만 보면 답이 나오는 규칙이다.

        같은 종류로의 전환은 **멱등 허용**이다(`Node.change_type` 과 같은 판단) — 아무것도
        하지 않고 통과한다. 재시도가 에러가 되지 않게, 그리고 멀쩡한 페어링을 끊지 않게.

        Args:
            device_type: 바꿔 갈 종류.
            now: 전환 시각. 실제로 바뀔 때만 `updated_at` 에 담긴다.

        Raises:
            AppException: 허브가 출발지든 도착지든이면
                DEVICE_TYPE_CHANGE_FORBIDDEN(400).
        """
        if not self.can_change_type(device_type):
            raise AppException(DeviceErrorCode.DEVICE_TYPE_CHANGE_FORBIDDEN)
        if self.device_type is device_type:
            return
        self.device_type = device_type
        self.updated_at = now


def is_retired_state(retired_at: datetime | None) -> bool:
    """값 하나만으로 "폐기된 물건인가"를 판정한다.

    엔티티가 있으면 `Device.is_retired()` 를 쓴다. 이 함수는 **엔티티를 못 세우는 자리**를
    위한 것이다(`Member.is_usable_state` 와 같은 근거) — 두 컬럼만 조회한 어댑터, 원시값만
    쥔 도메인 서비스, 읽기 투영. 그 자리들이 `retired_at is not None` 을 각자 적고 있으면
    폐기의 뜻이 바뀔 때(예: 되살림 이력을 따로 들게 되면) 한쪽만 고치는 사고가 난다.

    특히 `announce` 게이트가 이 판정을 쓴다 — 폐기한 기기가 다시 꽂혔을 때 조용히 살아나면
    안 된다. 거기는 대장 한 줄을 세워 물어도 되고 컬럼 둘만 읽어도 되는 자리라, 어느 쪽으로
    가든 같은 답이 나오게 판정을 한 자리에 둔다.

    SQL 단계에서 거르는 자리는 또 다르다 — 아직 읽지 않은 행이라 파이썬 판정을 못 쓴다.
    그쪽은 `retired_at IS NULL` 술어를 쓰고, 이 함수와 같은 뜻이어야 한다.
    """
    return retired_at is not None
