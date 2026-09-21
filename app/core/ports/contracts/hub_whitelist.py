"""ports · Contract — 허브 화이트리스트 발행 계약과 노드 배치 원자가 주고받는 데이터.

다섯 타입이 산다.

- `WhitelistReplaceMessage`: 서버 → 허브로 나가는 Replace 메시지의 wire 모양(허브 화이트리스트
  설계 §2.1). `HubWhitelistService.build_publish` 가 조립하고, MQTT 발행 어댑터가 그대로
  `json.dumps` 한다. **주소 불변식(canonical 소문자·정렬·중복 없음·최대 12개)을 스스로
  지킨다** — 이 타입을 들고 있다는 사실 자체가 그 계약을 만족한다는 증명이어야 한다(Vo/
  Contract 부품의 "생성 시점에 한 번 검증하고 영원히 유효하다"). `HubWhitelistService` 가
  다듬어 넘기는 것이 정상 경로지만, 그 다듬는 규칙이 이 타입 밖에서만 서면 다른 생성자
  (테스트·다음 판의 새 호출부)가 검증을 우회할 수 있다 — 그래서 검증은 여기 한 번 더 선다.
- `NodeMacView`: 저장소가 조회로 올리는 투영(View) — 그 허브 밑 노드 한 대의 MAC 과 폐기
  여부. **폐기 제외는 이 타입이 아니라 `HubWhitelistService.addresses_of` 가 진다** — 저장소는
  판정 없이 있는 그대로(폐기된 것 포함) 돌려준다(`NodeRepository.list_member_macs`).
- `NodeAttachFacts`: `NodeRepository.attach` 원자가 락 안에서 모은 사실(그 MAC 의 기존 행 ·
  이 허브 밑의 전체 멤버 목록)을 판정 콜백(`NodePlacementService.attach`)에 넘기는 봉투다.
  "몇 명이 활성인가"라는 셈은 여기 없다 — 그 셈은 `addresses_of(members)` 의 길이로만
  하고(정본 하나), 이 봉투는 그 계산의 재료(`members`)만 나른다.
- `NodePlacementOutcome`: `NodePlacementService.attach` 가 돌려주는 결과 — 배치된 노드와,
  같은 매장 안에서 다른 허브로 옮겨진 경우 그 옛 허브(최종 검수 결정 C). 옛 허브가
  있으면 usecase 가 그 허브에도 화이트리스트를 다시 발행해야 한다.
- `NodeUnplacement`: `NodeRepository.delete_if_unreported` 와 `NodePlacementService.unplace`
  가 돌려주는 결과 — 지워진 노드와, 지워지며 함께 끊긴 에어컨 페어링(있었다면)을 함께
  알린다. 라우터가 `unpaired_aircon_id` 로 그대로 응답에 싣는다(§9.2).
"""

from __future__ import annotations

import re
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.domain.models.device.node import Node

# 계약(mqtt-transport.md)이 요구하는 정수 범위 — "1 through UINT32_MAX", wrap 없음.
UINT32_MAX = 4294967295

# 계약(mqtt-transport.md) — "The app maximum is 12 addresses". 이 상수는 이 타입 자신의
# 불변식(생성 시점 검증)이고, 실제 한도(`min(12, capacity)`)를 재는 정본은
# `HubWhitelistService.limit_for` 다 — 둘은 같은 숫자를 다른 이유로 쓴다: 여기는 "이 타입이
# 절대 못 넘는 절대 상한", 그쪽은 "지금 이 허브에 허용된 한도"다.
_HARD_LIMIT = 12

# canonical 소문자 MAC 하나 — `AA:BB:CC:DD:EE:FF` 이 아니라 `aa:bb:cc:dd:ee:ff` 형식이다.
# `MacAddress` 값객체(도메인)는 **대문자**를 canonical 로 삼는데, 이 타입은 **소문자**를
# 요구한다 — 계약(§2.1) 자체가 "normalized to lowercase" 라고 못박은 wire 표기라서다. 그래서
# `MacAddress` 를 재사용하지 않고 이 파일에 자기 패턴을 따로 둔다(서로 다른 대문자 규칙을
# 한 값객체에 억지로 합치면 어느 한쪽이 거짓말을 하게 된다).
_LOWERCASE_MAC_PATTERN = re.compile(r"^([0-9a-f]{2}:){5}[0-9a-f]{2}$")


class WhitelistReplaceMessage(BaseModel):
    """허브에 보낼 Replace 메시지 한 건. `op`·`address_type` 은 계약이 고정한 상수다."""

    model_config = ConfigDict(frozen=True)

    op: Literal["replace"] = "replace"
    address_type: Literal["public"] = "public"
    # `strict=True` — 검수 지적 #6(2단계). pydantic 의 기본(lax) 모드는 `bool`(`True`→`1`)·
    # `str`(`"1"`→`1`) 을 조용히 정수로 접는다. `bool` 은 `int` 의 서브클래스라 `ge`/`le` 만으로는
    # 안 걸러진다 — revision 이 실수로 `True`/`False` 가 되는 호출부 버그를 "1" 이라는
    # 그럴듯한 값으로 감춘다. strict 는 정확히 `int` 만 받는다.
    request_id: int = Field(strict=True, ge=1, le=UINT32_MAX)
    revision: int = Field(strict=True, ge=1, le=UINT32_MAX)
    addresses: tuple[str, ...] = ()

    @field_validator("addresses")
    @classmethod
    def _each_address_is_canonical_lowercase(cls, addresses: tuple[str, ...]) -> tuple[str, ...]:
        malformed = [a for a in addresses if not _LOWERCASE_MAC_PATTERN.match(a)]
        if malformed:
            raise ValueError(f"주소가 canonical 소문자 MAC 형식(aa:bb:cc:dd:ee:ff)이 아니다: {malformed}")
        return addresses

    @model_validator(mode="after")
    def _addresses_are_sorted_unique_and_within_the_hard_limit(self) -> "WhitelistReplaceMessage":
        if len(self.addresses) > _HARD_LIMIT:
            raise ValueError(f"주소가 {len(self.addresses)}개다 — 계약 상한 {_HARD_LIMIT}개를 넘는다")
        if len(set(self.addresses)) != len(self.addresses):
            raise ValueError(f"중복된 주소가 있다: {self.addresses}")
        if list(self.addresses) != sorted(self.addresses):
            raise ValueError(f"주소가 정렬돼 있지 않다: {self.addresses}")
        return self


class NodeMacView(BaseModel):
    """ports · View — 그 허브 밑 노드 한 대의 MAC 과 폐기 여부(대장 조인 결과).

    `NodeRepository.list_member_macs` 의 반환 원소다. **판정하지 않는다** — 폐기(`retired`)
    여부는 그대로 싣기만 하고, 그것을 걸러 화이트리스트 목록으로 좁히는 판정은
    `HubWhitelistService.addresses_of` 하나가 진다(허브 화이트리스트 설계 2단계 정리,
    2026-09-21 — 폐기 제외 규칙이 SQL 과 도메인 두 곳에 갈리는 것을 막는다).
    """

    model_config = ConfigDict(frozen=True)

    mac_address: str
    retired: bool = False


class NodeAttachFacts(BaseModel):
    """`NodeRepository.attach` 가 락 안에서 모아 판정 콜백에 넘기는 사실.

    저장소는 판정하지 않는다(포트 부품 §8) — "그 MAC 의 기존 행이 있나, 있다면 어느 허브
    것인가"와 "지금 이 허브 밑에 무엇이 있나"(원문 그대로, 폐기 포함)만 싣는다. "몇 명이
    활성인가"는 이 타입이 안 센다 — `HubWhitelistService.addresses_of(members)` 의 길이가
    유일한 셈법이고, `NodePlacementService.attach` 가 그 자리에서 그 함수를 부른다. 셈법이
    포트와 도메인 두 곳에 갈리면 한쪽만 자란다(같은 이유로 이미 한 번 겪은 사고 —
    `registry_gate` 모듈 docstring).

    `device_retired` 는 2단계 검수(#2, 2026-09-21)로 추가됐다 — `RegistryGate` 의 폐기
    판정은 이 원자보다 **먼저**, 별도 트랜잭션에서(잠금 없이) 읽으므로, 그 판정과 이
    원자의 락 사이에 다른 트랜잭션이 그 물건을 폐기하면 이미 폐기된 물건이 배치될 수
    있다. 이 원자가 대장(`devices`) 행을 **다시** 잠그고 읽은 값을 여기 실어, 그 창을
    락으로 닫는다(`NodePlacementService.attach` 가 이 값으로 재판정한다).

    `existing_hub_store_id` 는 최종 검수 결정(C, 2026-09-21)으로 추가됐다 — `existing`
    이 이 허브(target) 가 아닌 다른 허브 밑에 있을 때, 그 다른 허브가 **같은 매장인지**를
    판정 콜백이 알아야 "옮긴다"와 "거부한다"를 가른다. 저장소는 그 다른 허브의 매장을
    여기 실어만 준다(판정은 여전히 도메인의 몫) — 그래서 이 원자는 대상 노드가 다른
    허브에 있을 때 그 허브도 함께 잠근다(락 순서는 두 허브 id 오름차순, 교착 방지).
    `None` 은 "어느 매장에도 안 속함"(`hubs.store_id IS NULL`)이지 "모른다"가 아니다 —
    그 경우도 이동 허용이다(최종 검수 지적 2번, `NodePlacementService.attach` 의 `decide`).

    `existing_hub_name`·`existing_store_name` 은 최종 검수 지적(중간, 3번, 2026-09-21)으로
    추가됐다 — **다른 매장** 충돌(409 `NODE_PLACED_ON_OTHER_HUB`)의 에러 메시지가 "어느
    허브·어느 매장인지"를 사람 말로 대야 한다(선례 `placement_conflict._placement_detail`
    과 같은 근거). `existing_store_name` 은 그 다른 허브가 무소속이면(`existing_hub_store_id`
    가 `None`) 같이 `None` 이다 — 그 경우는 애초에 거부 갈래에 안 오지만(지적 2번), 방어적으로
    없는 매장 이름을 지어내지 않는다.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    existing: Optional[Node] = None
    members: tuple[NodeMacView, ...] = ()
    device_retired: bool = False
    existing_hub_store_id: Optional[UUID] = None
    existing_hub_name: Optional[str] = None
    existing_store_name: Optional[str] = None


class NodePlacementOutcome(BaseModel):
    """`NodePlacementService.attach` 의 반환 — 배치된 노드와, 이동이었다면 그 옛 허브.

    최종 검수 결정(C, 2026-09-21) — 같은 매장 안에서는 배치가 노드를 다른 허브로
    "옮기는" 것도 허용한다(다른 매장이면 여전히 409 `NODE_PLACED_ON_OTHER_HUB`). 옮긴
    경우 `moved_from_hub_id` 에 옛 허브가 실린다 — 호출부(usecase)가 그 옛 허브에도
    화이트리스트를 다시 발행해야 한다는 신호다(옛 허브 목록에서 이 노드가 빠졌으므로).
    새 배치·같은 허브 재배치(멱등)면 `None` 이다.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    node: Node
    moved_from_hub_id: Optional[UUID] = None


class NodeUnplacement(BaseModel):
    """되돌리기(unplace) 한 건의 결과 — 지운 노드와, 함께 끊긴 에어컨 페어링."""

    model_config = ConfigDict(frozen=True)

    node_id: UUID
    unpaired_aircon_id: Optional[UUID] = None
