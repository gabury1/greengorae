"""domain · Service — "이 노드를 이 허브에 붙여도 되나 / 뗄 수 있나"를 소유한다."""

from __future__ import annotations

from datetime import datetime
from typing import Optional
from uuid import UUID

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.domain.models.device.node import Node
from app.core.domain.services.device.hub_whitelist_service import HubWhitelistService
from app.core.domain.services.device.registry_gate import RegistryGate
from app.core.ports.contracts.hub_whitelist import (
    NodeAttachFacts,
    NodePlacementOutcome,
    NodeUnplacement,
)
from app.core.ports.repositories.node_repository import NodeRepository

# 배치 API 는 노드 종류를 구체적으로 지정받지 않는다 — 대장(`devices`)이 이미 아는 값을
# 그대로 쓴다. 게이트는 "노드 종류 중 아무거나인가"만 묻는다.
_NODE_KINDS = frozenset({DeviceType.SENSOR_NODE, DeviceType.IR_NODE})


def _cross_store_conflict_detail(
    *, hub_id: UUID, node_id: UUID, hub_name: Optional[str], store_name: Optional[str]
) -> str:
    """409 `NODE_PLACED_ON_OTHER_HUB`(다른 매장 충돌) 한 줄 — 어디인지 · 다음 행동.

    선례는 `placement_conflict._placement_detail`
    (기기 삭제·폐기가 배치 줄에 막힐 때)이고 같은 근거를 쓴다 — **매장이 빌 수 있다**는
    점도 같다(그 매장에 방어적으로 대응한다: 없으면 이름을 지어내지 않고 허브만 댄다).
    다만 그 함수를 그대로 빌려 쓰지 않는다 — 이쪽 축은 "노드-허브" 소속이라 재료
    (`DevicePlacementView`)가 다르고, 그 함수 docstring 이 "모듈 밖으로 안 내보낸다"고
    이미 못박았다. 이 함수도 같은 이유로 이 모듈 밖에 안 나간다 — 이 메시지의 소유자는
    `NodePlacementService.attach` 의 `decide` 하나뿐이다.

    `hub_id`·`node_id` 는 이름이 없어도(대역·구버전 데이터) 항상 실린다 — 라우터
    테스트(`test_node_placed_on_other_hub_detail_carries_the_existing_hub_and_node`)가
    이 두 값의 문자열 포함을 계약으로 잰다.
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
        registry_gate: RegistryGate,
        hub_whitelist_service: HubWhitelistService,
    ):
        self.node_repository = node_repository
        self.registry_gate = registry_gate
        self.hub_whitelist_service = hub_whitelist_service

    def attach(
        self, *, store_id: UUID, hub_id: UUID, mac_address: str, limit: int, now: datetime
    ) -> NodePlacementOutcome:
        """노드를 허브 밑에 붙인다. 대장 게이트를 지난 뒤 저장소 원자에 판정을 맡긴다.

        같은 허브로의 재배치는 **멱등**이다 — 기존 행을 그대로 돌려준다(발행 여부는
        호출부인 유즈케이스의 몫이다). **같은 매장의 다른 허브에 있으면 옮긴다** —
        `NodePlacementOutcome.moved_from_hub_id` 가 그 옛 허브를 싣는다.

        `store_id` 는 그대로 저장소 원자(`NodeRepository.attach`)에 넘긴다 — 매장 경계
        재확인은 이 서비스가 아니라 그 원자의 락 술어가 진다(그 포트 docstring 참조).
        같은 원자가 "다른 허브에 있다면 그 허브가 같은 매장인가"도
        `facts.existing_hub_store_id` 로 함께 알려준다.

        Raises:
            AppException: 대장에 없으면 DEVICE_NOT_REGISTERED, 폐기됐으면 DEVICE_RETIRED
                (게이트에서 걸리거나, 게이트 통과 뒤 원자 락 안에서 재확인돼 걸린다),
                대장이 노드 종류가 아니면 DEVICE_TYPE_MISMATCH(이상
                `require_in_registry`) · **다른 매장**의 다른 허브에 이미 있으면
                NODE_PLACED_ON_OTHER_HUB · 허브의 활성 노드 수가 `limit` 에 닿았으면
                HUB_NODE_LIMIT_EXCEEDED.
        """
        device = self.registry_gate.require_in_registry(mac_address, expected=_NODE_KINDS, role="node")
        # 게이트가 돌려준 **정규형**(`device.mac_address.value`, canonical
        # 대문자)을 아래로 넘긴다. 입력 `mac_address`(채널이 받은 그대로)를 그대로
        # 내려보내면, 소문자로 들어온 요청이 devices·nodes 조회에서 빈손이 되고
        # `Node.place` 의 INSERT 가 `fk_nodes_mac_address_devices`(대장은 대문자)에
        # 걸려 번역 없는 IntegrityError(500)로 샜다. 대장의 PK 라 표기가 흔들리면 같은
        # 물건이 두 줄로 갈리는 것과 같은 값의 문제다(`MacAddress` 값객체 docstring).
        canonical_mac = device.mac_address.value
        moved_from_hub_id: UUID | None = None

        def decide(facts: NodeAttachFacts) -> Node:
            nonlocal moved_from_hub_id
            # 원자가 대장 행을 다시 잠그고 읽은 값 — 게이트 통과 이후의 동시 폐기를 잡는다.
            if facts.device_retired:
                raise AppException(DeviceErrorCode.DEVICE_RETIRED)
            if facts.existing is not None and facts.existing.hub_id == hub_id:
                return facts.existing  # 같은 허브 — 멱등, 그대로 돌려준다(한도도 안 잰다)
            if facts.existing is not None:
                # 다른 허브에 있다 — 같은 매장이거나 **어느 매장에도 안 속했으면** 옮기고,
                # 다른 매장 것이면 거절한다. `existing_hub_store_id is None` 은 그 허브가
                # `HubService.unassign` 으로 매장에서 떨어진 상태(`hubs.store_id` nullable,
                # 마이그레이션 20260608_0001)라는 뜻이지 "다른 매장"이 아니다 — 어느 매장도
                # 안 침범하므로 옮겨도 안전하다.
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
            # 여기 도달하면 "새로 들어옴"(existing 없음) 이거나 "이동"(다른 허브 소속,
            # 같은 매장)이다 — 둘 다 이 허브 입장에서는 노드가 새로 더해지는 것이라
            # 한도를 같은 자리에서 잰다(한도가 두 벌로 갈리지 않게). "몇 명이 활성인가"
            # == `addresses_of(members)` 의 길이 — 폐기 제외 규칙의 유일한 정본이다
            # (포트 `NodeAttachFacts` docstring).
            active = self.hub_whitelist_service.addresses_of(facts.members)
            if len(active) >= limit:
                raise AppException(DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED)
            if facts.existing is not None:
                # 이동 — 행·이력·페어링(aircon_id)은 그대로 두고 hub_id 만 바꾼다.
                return facts.existing.model_copy(update={"hub_id": hub_id, "updated_at": now})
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
        """배치 실수를 되돌린다 — **한 번도 보고하지 않은 노드에 한해서만.**

        `now` 는 이 슬롯이 스스로 쓰지 않는다(삭제라 갱신할 시각이 없다) — 형제
        슬롯(`attach`)과 시그니처를 맞추고, 호출부(유즈케이스)가 감사 로그 등에 같은
        시각을 쓸 수 있게 받아 둔다.

        `store_id` 는 그대로 저장소 원자(`NodeRepository.delete_if_unreported`)에
        넘긴다 — 매장 경계 재확인은 그 원자의 락 술어가 진다.

        Raises:
            AppException: 그 허브의 노드가 아니면 NODE_NOT_CONNECTED(404). 허브가 없거나
                `store_id` 가 안 맞으면 HUB_NOT_FOUND(404, 원자의 재확인). 한 번이라도
                보고했거나(`last_seen_at is not None`) 이력이 있으면
                NODE_ALREADY_REPORTED(409) — 저장소가 그 판정 결과로 `None` 을 돌려주면
                이 코드로 번역한다.
        """
        node = self.node_repository.find(node_id)
        if node is None or not node.belongs_to_hub(hub_id):
            raise AppException(DeviceErrorCode.NODE_NOT_CONNECTED)
        result = self.node_repository.delete_if_unreported(store_id=store_id, hub_id=hub_id, node_id=node_id)
        if result is None:
            raise AppException(DeviceErrorCode.NODE_ALREADY_REPORTED)
        return result
