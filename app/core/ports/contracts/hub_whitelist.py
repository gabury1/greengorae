"""ports · Contract — 허브 화이트리스트 발행 계약과 노드 배치 원자가 주고받는 데이터.

세 타입이 산다.

- `WhitelistReplaceMessage`: 서버 → 허브로 나가는 Replace 메시지의 wire 모양(허브 화이트리스트
  설계 §2.1). `HubWhitelistService.build_publish` 가 조립하고, MQTT 발행 어댑터가 그대로
  `json.dumps` 한다.
- `NodeAttachFacts`: `NodeRepository.attach` 원자가 락 안에서 모은 사실(그 MAC 의 기존 행 ·
  허브 밑 살아있는 노드 수)을 판정 콜백(`NodePlacementService.attach`)에 넘기는 봉투다.
  판정은 도메인이 지고, 이 원자는 "무엇을 잠갔는가"만 싣는다.
- `NodeUnplacement`: `NodeRepository.delete_if_unreported` 와 `NodePlacementService.unplace`
  가 돌려주는 결과 — 지워진 노드와, 지워지며 함께 끊긴 에어컨 페어링(있었다면)을 함께
  알린다. 라우터가 `unpaired_aircon_id` 로 그대로 응답에 싣는다(§9.2).
"""

from __future__ import annotations

from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.core.domain.models.device.node import Node

# 계약(mqtt-transport.md)이 요구하는 정수 범위 — "1 through UINT32_MAX", wrap 없음.
UINT32_MAX = 4294967295


class WhitelistReplaceMessage(BaseModel):
    """허브에 보낼 Replace 메시지 한 건. `op`·`address_type` 은 계약이 고정한 상수다.

    `addresses` 는 이미 소문자·정렬·한도 이내로 다듬어진 값을 받는다 — 그 다듬는 규칙의
    정본은 `HubWhitelistService`(주소 canonical화·정렬은 `addresses_of`, 개수 초과 판정은
    `build_publish`)다. 이 타입 자신은 `request_id`·`revision` 의 정수 범위만 스스로 지킨다
    (계약 §2.1 재인용: "exact integers from 1 through UINT32_MAX … revision does not wrap").
    """

    model_config = ConfigDict(frozen=True)

    op: Literal["replace"] = "replace"
    address_type: Literal["public"] = "public"
    request_id: int = Field(ge=1, le=UINT32_MAX)
    revision: int = Field(ge=1, le=UINT32_MAX)
    addresses: tuple[str, ...] = ()


class NodeAttachFacts(BaseModel):
    """`NodeRepository.attach` 가 락 안에서 모아 판정 콜백에 넘기는 사실.

    저장소는 판정하지 않는다(포트 부품 §8) — "그 MAC 의 기존 행이 있나, 있다면 어느 허브
    것인가"와 "지금 이 허브 밑에 살아있는(폐기 안 된) 노드가 몇인가"만 싣는다. 어느 쪽으로
    갈지(멱등 반환·다른 허브 거부·한도 초과 거부·신규 배치)는 `NodePlacementService.attach`
    가 이 사실을 보고 정한다.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    existing: Optional[Node] = None
    active_node_count: int = 0


class NodeUnplacement(BaseModel):
    """되돌리기(unplace) 한 건의 결과 — 지운 노드와, 함께 끊긴 에어컨 페어링."""

    model_config = ConfigDict(frozen=True)

    node_id: UUID
    unpaired_aircon_id: Optional[UUID] = None
