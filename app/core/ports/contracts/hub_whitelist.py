"""ports · Contract — 허브 화이트리스트 발행 계약과 노드 배치 원자가 주고받는 데이터."""

from __future__ import annotations

import re
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.domain.models.device.node import Node

UINT32_MAX = 4294967295  # revision·request_id 범위 1..UINT32_MAX (mqtt-transport.md)

WHITELIST_HARD_LIMIT = 12  # 허브 한 대에 실을 수 있는 주소 상한 (mqtt-transport.md)

# wire 는 소문자 MAC 이다. 도메인 `MacAddress` 는 대문자가 canonical 이라 따로 둔다.
_LOWERCASE_MAC_PATTERN = re.compile(r"^([0-9a-f]{2}:){5}[0-9a-f]{2}$")


class HubWhitelistCommand(BaseModel):
    """허브에 보낼 화이트리스트 교체 명령 한 건. `op`·`address_type` 은 계약이 고정한 상수다."""

    model_config = ConfigDict(frozen=True)

    op: Literal["replace"] = "replace"
    address_type: Literal["public"] = "public"
    # strict — lax 모드는 `True`·`"1"` 을 조용히 1 로 접는다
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
    def _addresses_are_sorted_unique_and_within_the_hard_limit(self) -> "HubWhitelistCommand":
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
    """ports · View — 허브 밑 노드 한 대의 MAC 과 폐기 여부. 거르는 건 `HubWhitelistService.addresses_of`."""

    model_config = ConfigDict(frozen=True)

    mac_address: str
    retired: bool = False


class NodeAttachFacts(BaseModel):
    """`NodeRepository.attach` 가 락 안에서 모아 판정 콜백에 넘기는 사실. 저장소는 판정하지 않는다."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    existing: Optional[Node] = None  # 그 MAC 의 기존 노드 행
    members: tuple[NodeMacView, ...] = ()  # 대상 허브 밑 노드 전부(폐기 포함)
    device_retired: bool = False  # 락 안에서 대장을 다시 읽은 폐기 여부 — 게이트 뒤의 창을 닫는다
    existing_hub_store_id: Optional[UUID] = None  # 기존 허브의 매장. None 은 매장 없음(이동 허용)
    existing_hub_name: Optional[str] = None  # 다른 매장 409 메시지용
    existing_store_name: Optional[str] = None  # 다른 매장 409 메시지용


class NodePlacementOutcome(BaseModel):
    """`NodePlacementService.attach` 의 반환 — 배치된 노드와, 이동이었다면 그 옛 허브."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    node: Node
    moved_from_hub_id: Optional[UUID] = None  # 옮겼을 때만 — 옛 허브에도 다시 발행해야 한다


class NodeUnplacement(BaseModel):
    """해제 한 건의 결과 — 뗀 노드(행은 남는다)와 함께 끊긴 에어컨 페어링."""

    model_config = ConfigDict(frozen=True)

    node_id: UUID
    mac_address: str
    unpaired_aircon_id: Optional[UUID] = None
