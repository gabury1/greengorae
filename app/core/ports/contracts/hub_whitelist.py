"""ports · Contract — 허브 화이트리스트 발행 계약과 노드 배치 원자가 주고받는 데이터."""

from __future__ import annotations

import re
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.domain.models.device.node import Node

# 계약(mqtt-transport.md)이 요구하는 정수 범위 — "1 through UINT32_MAX", wrap 없음.
UINT32_MAX = 4294967295

# 계약(mqtt-transport.md) — "The app maximum is 12 addresses". 이 값은 이 타입 자신의
# 불변식(생성 시점 검증)이자, 실제 한도(`min(WHITELIST_HARD_LIMIT, capacity)`)를 재는
# `HubWhitelistService.limit_for` 가 쓰는 절대 상한이다 — 두 자리가 같은 숫자를 다른
# 이유로 쓰므로 공개 상수 하나로 묶는다: 여기는 "이 타입이 절대 못 넘는 절대 상한",
# 그쪽은 "지금 이 허브에 허용된 한도".
WHITELIST_HARD_LIMIT = 12

# canonical 소문자 MAC 하나 — `AA:BB:CC:DD:EE:FF` 이 아니라 `aa:bb:cc:dd:ee:ff` 형식이다.
# `MacAddress` 값객체(도메인)는 **대문자**를 canonical 로 삼는데, 이 타입은 **소문자**를
# 요구한다 — 계약(mqtt-transport.md)이 "normalized to lowercase" 라고 못박은 wire
# 표기라서다. 그래서
# `MacAddress` 를 재사용하지 않고 이 파일에 자기 패턴을 따로 둔다(서로 다른 대문자 규칙을
# 한 값객체에 억지로 합치면 어느 한쪽이 거짓말을 하게 된다).
_LOWERCASE_MAC_PATTERN = re.compile(r"^([0-9a-f]{2}:){5}[0-9a-f]{2}$")


class WhitelistReplaceMessage(BaseModel):
    """허브에 보낼 Replace 메시지 한 건. `op`·`address_type` 은 계약이 고정한 상수다."""

    model_config = ConfigDict(frozen=True)

    op: Literal["replace"] = "replace"
    address_type: Literal["public"] = "public"
    # `strict=True` — pydantic 의 기본(lax) 모드는 `bool`(`True`→`1`)·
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
        if len(self.addresses) > WHITELIST_HARD_LIMIT:
            raise ValueError(
                f"주소가 {len(self.addresses)}개다 — 계약 상한 {WHITELIST_HARD_LIMIT}개를 넘는다"
            )
        if len(set(self.addresses)) != len(self.addresses):
            raise ValueError(f"중복된 주소가 있다: {self.addresses}")
        if list(self.addresses) != sorted(self.addresses):
            raise ValueError(f"주소가 정렬돼 있지 않다: {self.addresses}")
        return self


class NodeMacView(BaseModel):
    """ports · View — 그 허브 밑 노드 한 대의 MAC 과 폐기 여부(대장 조인 결과).

    `NodeRepository.list_member_macs` 의 반환 원소다. **판정하지 않는다** — 폐기(`retired`)
    여부는 그대로 싣기만 하고, 그것을 걸러 화이트리스트 목록으로 좁히는 판정은
    `HubWhitelistService.addresses_of` 하나가 진다 — 폐기 제외 규칙이 SQL 과 도메인 두
    곳에 갈리는 것을 막는다.
    """

    model_config = ConfigDict(frozen=True)

    mac_address: str
    retired: bool = False


class NodeAttachFacts(BaseModel):
    """`NodeRepository.attach` 가 락 안에서 모아 판정 콜백에 넘기는 사실.

    저장소는 판정하지 않는다 — "그 MAC 의 기존 행이 있나, 있다면 어느 허브 것인가"와
    "지금 이 허브 밑에 무엇이 있나"(원문 그대로, 폐기 포함)만 싣는다. "몇 명이 활성인가"는
    이 타입이 안 센다 — `HubWhitelistService.addresses_of(members)` 의 길이가 유일한
    셈법이고, `NodePlacementService.attach` 가 그 자리에서 그 함수를 부른다.

    `device_retired` 는 `RegistryGateService` 의 폐기 판정이 이 원자보다 **먼저**, 별도
    트랜잭션에서(잠금 없이) 읽는 데서 온다 — 그 판정과 이 원자의 락 사이에 다른
    트랜잭션이 그 물건을 폐기하면 이미 폐기된 물건이 배치될 수 있다. 이 원자가
    대장(`devices`) 행을 **다시** 잠그고 읽은 값을 여기 실어, 그 창을 락으로 닫는다
    (`NodePlacementService.attach` 가 이 값으로 재판정한다).

    `existing_hub_store_id` 는 `existing` 이 이 허브(target) 가 아닌 다른 허브 밑에 있을
    때, 그 다른 허브가 **같은 매장인지**를 판정 콜백이 알아야 "옮긴다"와 "거부한다"를
    가르기 때문에 싣는다. 저장소는 그 다른 허브의 매장을 여기 실어만 준다(판정은 여전히
    도메인의 몫) — 그래서 이 원자는 대상 노드가 다른 허브에 있을 때 그 허브도 함께
    잠근다(락 순서는 두 허브 id 오름차순, 교착 방지). `None` 은 "어느 매장에도 안 속함"
    (`hubs.store_id IS NULL`)이지 "모른다"가 아니다 — 그 경우도 이동 허용이다
    (`NodePlacementService.attach` 의 `decide`).

    `existing_hub_name`·`existing_store_name` 은 **다른 매장** 충돌(409
    `NODE_PLACED_ON_OTHER_HUB`)의 에러 메시지가 "어느 허브·어느 매장인지"를 사람 말로
    대야 해서 싣는다(선례 `placement_conflict._placement_detail` 과 같은 근거).
    `existing_store_name` 은 그 다른 허브가 무소속이면(`existing_hub_store_id` 가 `None`)
    같이 `None` 이다 — 방어적으로 없는 매장 이름을 지어내지 않는다.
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

    같은 매장 안에서는 배치가 노드를 다른 허브로 "옮기는" 것도 허용한다(다른 매장이면
    여전히 409 `NODE_PLACED_ON_OTHER_HUB`). 옮긴 경우 `moved_from_hub_id` 에 옛 허브가
    실린다 — 호출부(usecase)가 그 옛 허브에도 화이트리스트를 다시 발행해야 한다는
    신호다(옛 허브 목록에서 이 노드가 빠졌으므로). 새 배치·같은 허브 재배치(멱등)면
    `None` 이다.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    node: Node
    moved_from_hub_id: Optional[UUID] = None


class NodeUnplacement(BaseModel):
    """되돌리기(unplace) 한 건의 결과 — 뗀 노드(행은 남고 소속만 비운다)와, 함께 끊긴 에어컨 페어링."""

    model_config = ConfigDict(frozen=True)

    node_id: UUID
    mac_address: str
    unpaired_aircon_id: Optional[UUID] = None
