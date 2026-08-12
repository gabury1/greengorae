"""domain · Entity — 기기 대장 한 줄.

**물건 하나**를 추적한다. 창고에 있든 매장에 붙어 있든, 같은 하드웨어면 같은 줄이다. 배치
(`hubs`·`nodes`)는 붙었다 떨어졌다 하지만 물건은 그 사이에도 살아 있으므로 엔티티다 —
매장을 옮겨도, 에어컨 페어링을 끊어도 이 줄은 그대로다.

- **PK 가 자연키(MAC)다 — 이 레포에서 uuid7 채번을 안 하는 첫 엔티티다.** 그래서 다른
  엔티티가 다 가진 `provision()` 류 팩토리가 여기엔 **없다**(그 자리 설명은 아래 클래스
  docstring). 없는 것이 누락이 아니라 결정이다.
- 상태는 보유 중(`retired_at is None`) → 폐기(`retired_at` 이 찍힘) 한 방향뿐이다. 되돌림은
  값을 지우는 것이라 전이가 아니고, 그 창구는 응용층이 진다.
- **값 제약은 품은 값이 진다** — `mac_address` 는 `MacAddress`(표기 정규화·거부),
  `device_type` 은 `DeviceType`(어휘). 이 타입이 직접 재는 것은 없다.
- 길이 상한을 필드 제약이 아니라 상수로만 두는 이유는 `MAX_LENGTHS` 주석에 있다.
- 저장 매핑과 짝이다 — `devices` 의 CHECK 가 `DeviceType` 과 같은 목록을 들고,
  `retired_at` 은 같은 이름의 nullable 컬럼이다.
- ⚠️ **`firmware_version` 이 이 레포에서 세 번째 벌이다**(`Hub` · `Node` · 여기). 걷지 않고
  두는 것은 앞의 둘을 건드리면 유즈케이스 열여덟이 함께 흔들리기 때문이다. **정본은 이쪽**
  이고, 값 체계가 서면 값객체로 올린다(설계 결정 D3).
"""

from __future__ import annotations

from datetime import datetime
from typing import ClassVar, Optional

from pydantic import BaseModel, ConfigDict

from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.domain.models.device.values.mac_address import MacAddress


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
