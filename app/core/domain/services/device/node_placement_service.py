"""domain · Service — "이 노드를 이 허브에 붙여도 되나 / 뗄 수 있나"를 소유한다."""

from __future__ import annotations

from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.domain.models.device.node import Node
from app.core.domain.services.device.hub_whitelist_service import HubWhitelistService
from app.core.domain.services.device.registry_gate_service import RegistryGateService
from app.core.ports.contracts.hub_whitelist import (
    NodeAttachFacts,
    NodeUnplacement,
)
from app.core.ports.repositories.node_repository import NodeRepository

# 게이트는 대장에 이미 적힌 종류를 그대로 쓴다 — 배치 API 는 종류를 따로 안 받는다.
_NODE_KINDS = frozenset({DeviceType.SENSOR_NODE, DeviceType.IR_NODE})


class NodePlacementOutcome(BaseModel):
    """`NodePlacementService.attach` 의 반환 — 배치된 노드와, 이동이었다면 그 옛 허브."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    node: Node
    moved_from_hub_id: Optional[UUID] = None  # 옮겼을 때만 — 옛 허브에도 다시 발행해야 한다


def _cross_store_conflict_detail(
    *, hub_id: UUID, node_id: UUID, hub_name: Optional[str], store_name: Optional[str]
) -> str:
    """409 `NODE_PLACED_ON_OTHER_HUB` 한 줄 — 어느 매장·허브인지와 다음 행동.

    모듈 밖으로 안 내보낸다 — 이 메시지의 소유자는 `attach` 의 `decide` 하나뿐이다.
    """
    where = f"허브 '{hub_name}'" if hub_name is not None else f"허브({hub_id})"
    if store_name is not None:
        where = f"매장 '{store_name}' 의 {where}"
    return (
        f"이미 {where} 에 배치된 노드입니다(hub_id={hub_id}, node_id={node_id})"
        " — 다른 매장에 배치된 노드입니다. 그 매장에서 먼저 정리해야 이 허브로 옮길 수 있습니다"
    )


class NodePlacementService:
    """사람이 만드는 노드-허브 배치·되돌리기의 판정."""

    def __init__(
        self,
        node_repository: NodeRepository,
        registry_gate: RegistryGateService,
        hub_whitelist_service: HubWhitelistService,
    ):
        self.node_repository = node_repository
        self.registry_gate = registry_gate
        self.hub_whitelist_service = hub_whitelist_service

    def attach(
        self, *, store_id: UUID, hub_id: UUID, mac_address: str, limit: int, now: datetime
    ) -> NodePlacementOutcome:
        """노드를 허브 밑에 붙인다. 대장 게이트를 지난 뒤 저장소 원자에 판정을 맡긴다.

        같은 허브 재배치는 멱등이다(기존 행 그대로 반환). 같은 매장의 다른 허브에,
        또는 어느 매장에도 안 속한 허브에 있으면 그 허브에서 옮긴다 —
        `NodePlacementOutcome.moved_from_hub_id` 가 옛 허브를 싣는다. 매장 경계
        재확인은 저장소 원자(`NodeRepository.attach`)의 락 술어가 진다.

        Raises:
            AppException: 대장에 없으면 DEVICE_NOT_REGISTERED, 폐기됐으면
                DEVICE_RETIRED, 대장이 노드 종류가 아니면 DEVICE_TYPE_MISMATCH,
                다른 매장의 다른 허브에 있으면 NODE_PLACED_ON_OTHER_HUB, 허브의
                활성 노드 수가 `limit` 에 닿았으면 HUB_NODE_LIMIT_EXCEEDED.
        """
        device = self.registry_gate.require_in_registry(mac_address, expected=_NODE_KINDS, role="node")
        canonical_mac = device.mac_address.value
        moved_from_hub_id: UUID | None = None

        def decide(facts: NodeAttachFacts) -> Node:
            nonlocal moved_from_hub_id
            if facts.device_retired:
                raise AppException(DeviceErrorCode.DEVICE_RETIRED)
            if facts.existing is not None and facts.existing.belongs_to_hub(hub_id):
                return facts.existing
            if facts.existing is not None:
                if facts.existing_hub_store_id is not None and facts.existing_hub_store_id != store_id:
                    raise AppException(
                        DeviceErrorCode.NODE_PLACED_ON_OTHER_HUB,
                        detail=_cross_store_conflict_detail(
                            hub_id=facts.existing.hub_id,
                            node_id=facts.existing.id,
                            hub_name=facts.existing_hub_name,
                            store_name=facts.existing_store_name,
                        ),
                    )
                moved_from_hub_id = facts.existing.hub_id
            active = self.hub_whitelist_service.addresses_of(facts.members)
            if len(active) >= limit:
                raise AppException(DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED)
            if facts.existing is not None:
                return facts.existing.place_on(hub_id, now=now)
            return Node.place(
                hub_id=hub_id,
                mac_address=canonical_mac,
                node_type=device.device_type.value,
                now=now,
            )

        node = self.node_repository.attach(
            store_id=store_id, hub_id=hub_id, mac_address=canonical_mac, decide=decide
        )
        return NodePlacementOutcome(node=node, moved_from_hub_id=moved_from_hub_id)

    def unplace(self, *, store_id: UUID, hub_id: UUID, node_id: UUID, now: datetime) -> NodeUnplacement:
        """노드를 허브에서 뗀다. 행은 남고 `hub_id`·`aircon_id` 가 비워진다.

        매장 경계·소속 확인은 저장소 원자(`NodeRepository.detach`)의 락 술어가 진다.

        Raises:
            AppException: 허브가 없거나 `store_id` 가 안 맞으면 HUB_NOT_FOUND. 그
                허브 소속이 아니면 NODE_NOT_CONNECTED.
        """
        return self.node_repository.detach(
            store_id=store_id, hub_id=hub_id, node_id=node_id, decide=lambda node: node.unplace(now=now)
        )
