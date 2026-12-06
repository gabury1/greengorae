import threading
from dataclasses import dataclass
from datetime import datetime, time, timezone
from decimal import Decimal
from time import monotonic as time_monotonic
from typing import Callable, Optional, Sequence
from uuid import UUID, uuid4

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.device import Device
from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.ports.contracts.composite import AirconWithNodesView, HubWithNodesView
from app.core.ports.contracts.hub_whitelist import UINT32_MAX, NodeAttachFacts, NodeMacView, NodeUnplacement
from app.core.ports.contracts.queue_message import QueueMessage
from app.core.adapters.outbound.cache.in_memory_cache import InMemoryCache
from app.core.domain.services.device.command_number_service import CommandNumberService
from app.core.ports.external.message_queue import MessageQueue
from app.core.ports.repositories.aircon_repository import AirconRepository
from app.core.ports.repositories.device_repository import DeviceRepository
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository
from app.core.ports.repositories.zone_repository import ZoneRepository
from app.core.ports.repositories.zone_schedule_change_repository import FEEDBACK_CAUSES
from app.core.ports.repositories.zone_schedule_repository import ZoneScheduleRepository
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.models.zone.schedule_change import ZoneScheduleChange
from app.core.domain.models.zone.zone import Zone
from app.core.ports.contracts.store import StoreAirconSnapshotView
from app.core.ports.queries.store_queries import StoreQueries
from app.core.ports.repositories.store_scope import ANY_STORE, UNSET, AnyStore, Unset
from app.core.domain.services.device.aircon_service import AirconService
from app.core.domain.services.device.node_service import NodeService
from app.core.domain.services.device.pairing_service import PairingService
from app.core.domain.services.device.hub_service import HubService
from app.core.domain.services.device.device_assignment_service import DeviceAssignmentService
from app.core.domain.services.device.hub_whitelist_service import HubWhitelistService
from app.core.domain.services.device.node_placement_service import NodePlacementService
from app.core.domain.services.device.registry_gate_service import RegistryGateService


# ---------------------------------------------------------------------------
# FakeDeviceRepository
# ---------------------------------------------------------------------------


class FakeDeviceRepository(AirconRepository):
    """Aircon 정본 포트(+ DeviceQueries)를 겸하고, 세 엔티티의 **상태**를 든다.

    Hub·Node 갈래는 `FakeHubRepository`·`FakeNodeRepository` 로 갈렸다(아래). 다른
    이유가 아니라 **슬롯 이름이 부딪히기 때문**이다 — 셋 다 `find`/`update` 를 열어서,
    한 클래스가 둘 이상을 지려면 어느 한쪽 슬롯이 이름을 잃는다. 그게 바로 정본 포트를
    엔티티별로 가른 이유고(설계문서: "세 엔티티가 한 클래스에 있으면 슬롯화 자체가
    성립하지 않는다") fake 도 같은 벽을 만난다. Node 는 2026-07-31 슬롯 전환에서
    `find_node`→`find` 로 이름을 얻으며 갈라져 나갔다.

    **상태는 여전히 이 클래스 하나가 든다.** 갈라져 나간 두 fake 는 같은 dict 를
    참조만 하므로 `fake_repo.nodes[...] = node` 로 심고 node 포트로 읽는 기존 테스트
    본문이 그대로 돈다 — 픽스처 배선만 바뀐다.
    """

    def __init__(self):
        self.hubs: dict[UUID, Hub] = {}
        self.nodes: dict[UUID, Node] = {}
        self.aircons: dict[UUID, Aircon] = {}
        self._hub_mac_index: dict[str, UUID] = {}
        # 허브 화이트리스트 대역 전용 — 실 어댑터(`PostgresNodeRepository`·
        # `PostgresHubRepository`)는 devices 를 조인해서 얻는 사실을, 이 fake 는 그
        # 테이블을 안 쥐고 있어 손으로 표시하는 집합·딕셔너리로 대신한다.
        self.retired_node_macs: set[str] = set()  # 이 MAC 의 대장 줄이 폐기됐다
        self.hub_whitelist_reports: dict[UUID, tuple[dict, datetime]] = {}
        self.hub_whitelist_revisions: dict[UUID, int] = {}  # 허브별 채번기 마지막 발급값
        # 409 detail 에 실을 매장 이름. 이 fake 는 `stores` 테이블 자체를 안 쥐므로,
        # 이름이 필요한 테스트만 이 딕셔너리를 채운다(없으면 `None` — 실 어댑터가 없는
        # 매장 이름을 지어내지 않는 것과 같다).
        self.store_names: dict[UUID, str] = {}

    def find_hub_with_nodes(self, store_id: UUID, hub_id: UUID) -> Optional[HubWithNodesView]:
        hub = self.hubs.get(hub_id)
        if hub is None or hub.store_id != store_id:
            return None
        nodes = [n for n in self.nodes.values() if n.hub_id == hub_id]
        return HubWithNodesView(hub=hub, nodes=nodes)

    # -- Aircon --

    def create(self, aircon: Aircon) -> Aircon:
        # 식별자·시각은 엔티티가 들고 온다 — fake 가 만들지 않는다.
        self.aircons[aircon.id] = aircon
        return aircon

    def update(
        self,
        *,
        store_id: UUID,
        aircon_id: UUID,
        mutate: Callable[[Aircon], None],
    ) -> Aircon:
        # 경계 판정이 "잠그는 SELECT" 자리다 — 실 어댑터와 같은 시점에 404 를 낸다.
        aircon = self.aircons.get(aircon_id)
        if aircon is None or aircon.store_id != store_id:
            raise AppException(DeviceErrorCode.AIRCON_NOT_FOUND)
        # 사본에 콜백을 먹이고 성공했을 때만 저장한다 — 콜백이 예외를 내면 실 어댑터는
        # 트랜잭션이 롤백돼 저장소가 안 더러워진다. 원본을 직접 바꾸면 그 롤백이 사라져
        # fake 밑에서만 통과하는 테스트가 생긴다.
        draft = aircon.model_copy(deep=True)
        mutate(draft)
        self.aircons[aircon_id] = draft
        return draft

    def delete(self, *, store_id: UUID, aircon_id: UUID) -> int:
        # 경계 판정이 "잠그는 SELECT" 자리다 — 실 어댑터와 같은 시점에 404 를 낸다.
        # 판정을 통과한 뒤에야 노드가 풀린다(타 매장 호출은 노드를 건드리지 않는다).
        aircon = self.aircons.get(aircon_id)
        if aircon is None or aircon.store_id != store_id:
            raise AppException(DeviceErrorCode.AIRCON_NOT_FOUND)
        unpaired = 0
        for node_id, node in self.nodes.items():
            if node.aircon_id == aircon_id:
                # 엔티티 메서드를 실제로 먹인다. `Node.unpair` 에는 판정이 없어서 실
                # 어댑터는 SQL 한 문장으로 하지만(포트 `unpair_all` 의 기준: 다건이냐가
                # 아니라 판정이 있느냐), 대역이 대입을 손으로 흉내내면 그 메서드가
                # 사라지거나 뜻이 바뀌어도 여기가 안 빨개진다.
                released = node.model_copy(deep=True)
                released.unpair(now=datetime.now(timezone.utc))
                self.nodes[node_id] = released
                unpaired += 1
        del self.aircons[aircon_id]
        return unpaired

    def find(
        self,
        *,
        store_id: UUID | AnyStore,
        aircon_id: UUID,
        for_update: bool = False,
    ) -> Optional[Aircon]:
        # `for_update` 는 받기만 하고 아무것도 안 한다 — 대역에는 잠글 행이 없다. 그래도
        # 시그니처에 있어야 한다: 없으면 켜는 호출부가 생기는 날 대역 밑에서만 TypeError 가
        # 난다.
        aircon = self.aircons.get(aircon_id)
        if aircon is None:
            return None
        if store_id is ANY_STORE or aircon.store_id == store_id:
            return aircon
        return None

    def find_all(self, *, store_id: UUID | AnyStore, ids: list[UUID] | Unset = UNSET) -> list[Aircon]:
        aircons = [a for a in self.aircons.values() if store_id is ANY_STORE or a.store_id == store_id]
        if ids is not UNSET:
            aircons = [a for a in aircons if a.id in set(ids)]
        return sorted(aircons, key=lambda a: a.id)

    def find_aircons_with_nodes(self, store_id: UUID) -> list[AirconWithNodesView]:
        result = []
        for aircon in self.aircons.values():
            if aircon.store_id != store_id:
                continue
            sensor_node = None
            ir_node = None
            for node in self.nodes.values():
                if node.aircon_id == aircon.id:
                    if node.node_type == "SENSOR_NODE":
                        sensor_node = node
                    elif node.node_type == "IR_NODE":
                        ir_node = node
            result.append(
                AirconWithNodesView(
                    aircon=aircon,
                    sensor_node=sensor_node,
                    ir_node=ir_node,
                )
            )
        return result

    def find_aircon_with_nodes(
        self,
        store_id: UUID,
        aircon_id: UUID,
    ) -> Optional[AirconWithNodesView]:
        aircon = self.find(store_id=store_id, aircon_id=aircon_id)
        if aircon is None:
            return None
        sensor_node = None
        ir_node = None
        for node in self.nodes.values():
            if node.aircon_id == aircon.id:
                if node.node_type == "SENSOR_NODE":
                    sensor_node = node
                elif node.node_type == "IR_NODE":
                    ir_node = node
        return AirconWithNodesView(aircon=aircon, sensor_node=sensor_node, ir_node=ir_node)


# ---------------------------------------------------------------------------
# FakeNodeRepository
# ---------------------------------------------------------------------------


class FakeNodeRepository(NodeRepository):
    """Node 정본 슬롯 + 원자 둘. **상태는 FakeDeviceRepository 와 같은 dict 를 공유한다.**

    `FakeHubRepository` 와 같은 규칙이다 — `.nodes`/`.hubs`/`.aircons` 를 복사하지 않고
    참조만 한다. 사본을 쥐면 "하나에 심고 다른 쪽으로 읽는" 기존 테스트가 조용히
    통과하거나 조용히 깨진다.

    실 어댑터와 **같은 시점에** 실패를 낸다: U 는 부재를 404 로 만들고, `claim_slot` 은
    매장 경계를 **쓰기 직전에** 다시 묻는다.
    """

    def __init__(self, state: FakeDeviceRepository):
        self.state = state

    @property
    def nodes(self) -> dict[UUID, Node]:
        return self.state.nodes

    # -- 원자 --

    def announce(self, node: Node) -> Optional[Node]:
        # 시각 셋은 엔티티 값이 아니라 저장소 시계다(실 어댑터의 `now()` 자리).
        now = datetime.now(timezone.utc)
        # mac 자연키로 get-or-create — 실 어댑터의 `ON CONFLICT (mac_address)` 자리다.
        # NOTE 갱신 집합을 늘리지 마라 — `aircon_id`·`install_location` 등은 운영자 값이라
        #    하트비트가 덮으면 안 된다(실 어댑터 `set_` 과 같은 키만 둔다).
        for existing in self.nodes.values():
            if existing.mac_address == node.mac_address:
                # 기존 행의 허브가 다르면 소속을 안 바꾸고 `None`. 존재 보장이 소속까지
                # 덮으면 관리자가 배치한 노드를 옛 허브의 재보고가 조용히 훔쳐 간다.
                if existing.hub_id != node.hub_id:
                    return None
                updated = existing.model_copy(
                    update={
                        "hub_id": node.hub_id,
                        "node_type": node.node_type,
                        "firmware_version": node.firmware_version,
                        "status": node.status,
                        "last_seen_at": now,
                        "updated_at": now,
                    }
                )
                self.nodes[existing.id] = updated
                return updated
        node = node.model_copy(update={"last_seen_at": now, "created_at": now, "updated_at": now})
        self.nodes[node.id] = node
        return node

    def announce_many(self, nodes: list[Node]) -> dict[str, Node]:
        # 실 어댑터는 한 문장이다. 대역은 단건을 차례로 불러 같은 결과를 낸다(소속이 안 맞으면 빠진다).
        macs = [node.mac_address for node in nodes]
        assert len(macs) == len(set(macs)), "한 문장에 같은 MAC 이 두 번이면 Postgres 가 거부한다"
        announced = {node.mac_address: self.announce(node) for node in nodes}
        return {mac: node for mac, node in announced.items() if node is not None}

    def claim_slot(self, *, aircon_id: UUID, node_id: UUID, now: datetime) -> Node:
        node = self.nodes.get(node_id)
        # 경계 판정이 "잠그는 SELECT" 자리다 — 실 어댑터는 이 질문을 쓰는 문장의 WHERE 로
        # 던진다("이 노드의 허브가 그 에어컨의 매장에 있나"). 못 찾는 것이 곧 거절이다.
        aircon = self.state.aircons.get(aircon_id) if node is not None else None
        hub = self.state.hubs.get(node.hub_id) if node is not None else None
        if aircon is None or hub is None or hub.store_id is None or hub.store_id != aircon.store_id:
            raise AppException(DeviceErrorCode.NODE_NOT_IN_STORE)
        # 점유 판정은 **엔티티가** 진다 — 실 어댑터가 대상 행을 `FOR UPDATE` 로 잡고
        # `Node.pair_with` 에 묻는 자리다. 대역이 인자만 담고 판정을 안 태우면
        # `NODE_ALREADY_PAIRED` 가 fake 밑에서 영영 안 걸려, 어댑터에서 그 판정을
        # 지워도 usecase 테스트가 초록이 된다(그 사고가 이 레포에서 실제로 났다).
        # 판정을 **먼저** 태운다 — 실패하면 실 어댑터는 트랜잭션이 롤백돼 아래 축출도
        # 함께 사라지므로, 대역도 아무것도 안 바꾼 채 나가야 한다.
        claimed = node.model_copy(deep=True)
        claimed.pair_with(aircon_id, now=now)
        # 선점자 축출 — 같은 (aircon_id, node_type) 슬롯을 비운다. 자기 자신은 제외한다
        # (같은 에어컨으로의 재페어링은 멱등).
        for other_id, other in list(self.nodes.items()):
            if other_id != node_id and other.aircon_id == aircon_id and other.node_type == node.node_type:
                evicted = other.model_copy(deep=True)
                evicted.unpair(now=now)
                self.nodes[other_id] = evicted
        self.nodes[node_id] = claimed
        return claimed

    def list_member_macs(self, hub_id: UUID) -> tuple[NodeMacView, ...]:
        """그 허브 밑 노드 전체 — MAC 과 폐기 여부. **판정하지 않는다**(포트 docstring).

        폐기 제외는 이 슬롯이 안 한다 — `HubWhitelistService.addresses_of` 한 곳에서만
        한다. `retired_node_macs` 는 이 fake 전용 표시(위 `FakeDeviceRepository` 참조) —
        실 어댑터는 `devices.retired_at` 을 조인해서 잰다.

        저장값(`node.mac_address`)은 이미 canonical 대문자라는 불변식에 기댄다(`attach`
        가 게이트의 정규형만 저장한다) — 그래서 여기서 `.upper()` 로 다시 접지 않는다.
        """
        return tuple(
            NodeMacView(
                mac_address=node.mac_address,
                retired=node.mac_address in self.state.retired_node_macs,
            )
            for node in self.nodes.values()
            if node.hub_id == hub_id
        )

    def attach(self, *, store_id: UUID, hub_id: UUID, mac_address: str, decide) -> Node:
        """허브 멤버 전체를 모아 판정 콜백에 넘기고, 그 결과를 그대로 저장한다.

        실 어댑터는 hubs 행 락(`id`·`store_id` 술어) → 그 MAC 의 nodes 행 락 → 멤버
        조회 순으로 원자로 묶는다(포트 docstring). fake 에는 경합이 없으므로 그 순서를
        딕셔너리 조회로 대신한다.

        허브가 없거나 그 매장 것이 아니면 `HUB_NOT_FOUND` 다 — 실 DB 는 `hubs FOR
        UPDATE` 가(`id`·`store_id` 둘 다 술어라) 0행이라 여기서도 같은 실패 형태를 낸다.

        `device_retired` 는 원자가 대장 행을 **다시** 잠그고 읽은 값이다. `RegistryGateService`
        가 이 원자보다 먼저 잠금 없이 읽은 값과 달리, 여기 값은 지금 이 순간의 것이라
        게이트 통과 이후의 동시 폐기를 잡는다 — 대역은 경합이 없으니 `retired_node_macs`
        를 그 자리에서 다시 읽는 것으로 "재잠금·재확인"을 흉내낸다.

        `existing_hub_store_id` 는 대상이 다른 허브에 있으면 그 허브의 매장을 함께 실어,
        `decide` 가 "같은 매장이니 옮긴다"를 판정할 수 있게 한다. `decide` 가 같은 `id`
        · 다른 `hub_id` 를 돌려주면(이동) 그대로 `self.nodes[result.id] = result` 로
        덮어써 옮긴다 — 실 어댑터처럼 멱등/이동을 갈라 쓰기를 건너뛸 필요가 없다(대역은
        쓰기 비용을 안 잰다).
        """
        hub = self.state.hubs.get(hub_id)
        if hub is None or hub.store_id != store_id:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
        existing = next((n for n in self.nodes.values() if n.mac_address == mac_address), None)
        existing_other_hub = (
            self.state.hubs.get(existing.hub_id)
            if existing is not None and existing.hub_id != hub_id
            else None
        )
        existing_hub_store_id = existing_other_hub.store_id if existing_other_hub is not None else None
        # 409 detail 이 실을 이름 둘. 매장 이름은 이 fake 가 `stores` 테이블을 안 쥐므로
        # `state.store_names` 에 손으로 채운 것만 있다.
        existing_hub_name = existing_other_hub.name if existing_other_hub is not None else None
        existing_store_name = (
            self.state.store_names.get(existing_hub_store_id) if existing_hub_store_id is not None else None
        )
        members = self.list_member_macs(hub_id)
        device_retired = mac_address in self.state.retired_node_macs
        result = decide(
            NodeAttachFacts(
                existing=existing,
                members=members,
                device_retired=device_retired,
                existing_hub_store_id=existing_hub_store_id,
                existing_hub_name=existing_hub_name,
                existing_store_name=existing_store_name,
            )
        )
        self.nodes[result.id] = result
        return result

    def detach(self, *, store_id: UUID, hub_id: UUID, node_id: UUID, decide):
        """허브에서 뗀다 — 행은 남고 `decide` 가 정한 값으로 갱신한다.

        매장 경계 실패는 `HUB_NOT_FOUND`, 그 허브 소속이 아니면 `NODE_NOT_CONNECTED`.
        """
        hub = self.state.hubs.get(hub_id)
        if hub is None or hub.store_id != store_id:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
        node = self.nodes.get(node_id)
        if node is None or node.hub_id != hub_id:
            raise AppException(DeviceErrorCode.NODE_NOT_CONNECTED)
        old_aircon_id = node.aircon_id
        mac_address = node.mac_address
        result = decide(node)
        self.nodes[node_id] = result
        return NodeUnplacement(node_id=result.id, mac_address=mac_address, unpaired_aircon_id=old_aircon_id)

    def unpair_all(self, *, hub_id: UUID) -> int:
        # `aircon_id is not None` 술어 — rowcount 가 곧 응답 본문의 unpaired_nodes 다.
        # 매장 경계도 락도 없다. 부르는 쪽이 허브 행을 이미 잡았다는 전제이고, 그 전제는
        # 실 어댑터와 같다(포트 docstring).
        now = datetime.now(timezone.utc)
        count = 0
        for node_id, node in self.nodes.items():
            if node.hub_id == hub_id and node.aircon_id is not None:
                released = node.model_copy(deep=True)
                # 실 어댑터는 SQL 한 문장이라 엔티티를 안 태운다(`Node.unpair` 에 판정이
                # 없어서다). 대역은 태운다 — 그 메서드에 판정이 생기는 날 여기가 먼저
                # 빨개져서 "어댑터도 따라가야 한다"를 말해 준다.
                released.unpair(now=now)
                self.nodes[node_id] = released
                count += 1
        return count

    # -- R --

    def find(self, node_id: UUID, *, for_update: bool = False) -> Optional[Node]:
        # `for_update` 는 시그니처만 맞춘다 — 대역에는 잠글 행이 없다. 그 인자가 실제로
        # `FOR UPDATE` 를 발행하는지는 어댑터 계약 테스트가 잰다.
        return self.nodes.get(node_id)

    def find_many(self, node_ids: Sequence[UUID]) -> list[Node]:
        return [self.nodes[node_id] for node_id in node_ids if node_id in self.nodes]

    def find_by(self, *, mac_address: str, for_update: bool = False) -> Optional[Node]:
        for node in self.nodes.values():
            if node.mac_address == mac_address:
                return node
        return None

    def find_all(
        self,
        *,
        store_id: UUID,
        hub_id: UUID | Unset = UNSET,
        aircon_id: UUID | None | Unset = UNSET,
        node_type: NodeType | Unset = UNSET,
    ) -> list[Node]:
        store_hub_ids = {h.id for h in self.state.hubs.values() if h.store_id == store_id}
        found = [n for n in self.nodes.values() if n.hub_id in store_hub_ids]
        # `UNSET` 은 술어 없음, `None` 은 aircon_id IS NULL(= 미배정 풀)이다.
        if aircon_id is not UNSET:
            found = [n for n in found if n.aircon_id == aircon_id]
        if hub_id is not UNSET:
            found = [n for n in found if n.hub_id == hub_id]
        if node_type is not UNSET:
            found = [n for n in found if n.node_type == node_type]
        return found

    # -- U --

    def update(self, node_id: UUID, mutate: Callable[[Node], None]) -> Node:
        node = self.nodes.get(node_id)
        if node is None:
            raise AppException(DeviceErrorCode.NODE_NOT_FOUND)
        # 사본에 콜백을 먹이고 성공했을 때만 저장한다 — 콜백이 예외를 내면 실 어댑터는
        # 트랜잭션이 롤백돼 저장소가 안 더러워진다.
        draft = node.model_copy(deep=True)
        mutate(draft)
        # `nodes.updated_at` 은 실 어댑터가 DB 시계(`now()`)로 덮어쓴다 — 콜백이 엔티티
        # 메서드에 준 `now` 는 그 컬럼에 안 닿는다(리포트 경로와 같은 시계를 쓰기 위해서다).
        draft.updated_at = datetime.now(timezone.utc)
        self.nodes[node_id] = draft
        return draft


# ---------------------------------------------------------------------------
# FakeHubRepository
# ---------------------------------------------------------------------------


class FakeHubRepository(HubRepository):
    """Hub 정본 슬롯 + 원자 둘. **상태는 FakeDeviceRepository 와 같은 dict 를 공유한다.**

    `.hubs`/`.nodes`/`._hub_mac_index` 를 복사하지 않고 참조만 한다 — 기존 테스트가
    `fake_repo.hubs[hub.id] = hub` 로 심고 서비스는 이 포트로 읽으므로, 사본을 쥐면
    그 둘이 갈려 테스트가 조용히 통과하거나 조용히 깨진다.

    실 어댑터와 **같은 시점에** 404 를 낸다(경계 판정 = 잠그는 SELECT 자리). 부재를
    조용히 넘기면 그 계약이 fake 밑에서만 다르게 산다.

    주요 협력자: `FakeDeviceRepository`(상태 보유 — 주입받아 참조만 한다).
    """

    def __init__(self, state: FakeDeviceRepository):
        self.state = state

    @property
    def hubs(self) -> dict[UUID, Hub]:
        return self.state.hubs

    @property
    def nodes(self) -> dict[UUID, Node]:
        return self.state.nodes

    # -- 원자 --

    def announce(self, hub: Hub) -> Hub:
        # 시각 셋은 엔티티 값이 아니라 저장소 시계다(실 어댑터의 `now()` 자리).
        now = datetime.now(timezone.utc)
        index = self.state._hub_mac_index
        if hub.mac_address in index:
            hub_id = index[hub.mac_address]
            existing = self.hubs[hub_id]
            # 저장소는 도메인이 결정한 status를 반영만 한다(실 repo와 동형).
            # NOTE `store_id`·`name`·`created_at` 을 되쓰지 마라 — 등록된 허브가 하트비트
            #      한 번에 매장에서 떨어지거나 이름이 MAC 으로 되돌아간다.
            existing = existing.model_copy(
                update={"status": hub.status, "last_seen_at": now, "updated_at": now}
            )
            self.hubs[hub_id] = existing
            return existing
        hub = hub.model_copy(update={"last_seen_at": now, "created_at": now, "updated_at": now})
        self.hubs[hub.id] = hub
        index[hub.mac_address] = hub.id
        return hub

    def announce_many(self, hubs: list[Hub]) -> dict[str, Hub]:
        # 실 어댑터는 한 문장이다. 대역은 단건을 차례로 불러 같은 결과를 낸다.
        macs = [hub.mac_address for hub in hubs]
        assert len(macs) == len(set(macs)), "한 문장에 같은 MAC 이 두 번이면 Postgres 가 거부한다"
        return {hub.mac_address: self.announce(hub) for hub in hubs}

    # `release` 슬롯은 없다 — 소속 해제는 U(`Hub.release_from_store` 콜백)이고
    # 자식 노드 해제는 `FakeNodeRepository.unpair_all` 이다. 둘을 묶는 것은
    # `HubService.unassign` 의 `UnitOfWork` 블록이고, 그 대역이 `FakeUnitOfWork` 다.

    def record_whitelist_report(self, *, hub_id: UUID, report: dict, observed_at: datetime) -> None:
        """허브가 보낸 원문을 그대로 덮어쓴다 — `Hub` 엔티티 왕복을 안 타는 전용 원자.

        `Hub` 는 이 값을 필드로 안 갖는다 — fake 도 같은 이유로 `hubs` 딕셔너리가
        아니라 별도 저장소(`state.hub_whitelist_reports`)에 둔다.
        """
        self.state.hub_whitelist_reports[hub_id] = (report, observed_at)

    def get_whitelist_report(self, *, hub_id: UUID) -> tuple[Optional[dict], Optional[datetime]]:
        """`record_whitelist_report` 가 써 둔 원문과 관측 시각을 그대로 읽는다.

        `hubs` 딕셔너리가 아니라 같은 별도 저장소(`state.hub_whitelist_reports`)를 본다 —
        `Hub` 엔티티가 이 값을 안 갖는 것과 같은 이유다.
        """
        return self.state.hub_whitelist_reports.get(hub_id, (None, None))

    def next_whitelist_revision(self, *, hub_id: UUID, floor: int) -> int:
        """`state.hub_whitelist_revisions` 를 채번기로 흉내낸다 — dict 갱신이라 동시성은
        안 잰다(그건 실 DB 통합 테스트의 몫이다). 부재·범위 밖은 실 어댑터와 같은
        예외로 갈린다."""
        if hub_id not in self.hubs:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
        current = self.state.hub_whitelist_revisions.get(hub_id, 0)
        revision = max(current + 1, floor)
        if revision > UINT32_MAX:
            raise ValueError(
                f"허브 화이트리스트 revision 이 계약 범위(1..{UINT32_MAX}) 밖이다: hub_id={hub_id}"
            )
        self.state.hub_whitelist_revisions[hub_id] = revision
        return revision

    # -- R --

    def find(
        self,
        *,
        store_id: UUID | AnyStore,
        hub_id: UUID,
        for_update: bool = False,
    ) -> Optional[Hub]:
        # `for_update` 는 dict 대역에 잠글 것이 없어 무시한다 — 받는 것 자체가 계약이라
        # 시그니처만 맞춘다(실 어댑터의 `with_for_update()` 자리).
        # `hub_id` 는 포트 시그니처가 `UUID`(Optional 아님)라 None 이 오면 그 자체가
        # 호출부 가드 누락이다 — dict.get(None) 이 우연히 None 을 돌려주는 것에 기대면
        # 그 가드가 지워져도 이 대역이 계속 초록으로 남는다.
        assert hub_id is not None, "hub_id=None 은 호출부가 조회 전에 걸렀어야 한다"
        hub = self.hubs.get(hub_id)
        if hub is None:
            return None
        if store_id is ANY_STORE or hub.store_id == store_id:
            return hub
        return None

    def find_many(self, *, store_id: UUID | AnyStore, hub_ids: Sequence[UUID]) -> list[Hub]:
        found = [self.hubs[hub_id] for hub_id in hub_ids if hub_id in self.hubs]
        if store_id is ANY_STORE:
            return found
        return [hub for hub in found if hub.store_id == store_id]

    def find_by(self, *, mac_address: str, for_update: bool = False) -> Optional[Hub]:
        hub_id = self.state._hub_mac_index.get(mac_address)
        if hub_id is None:
            return None
        return self.hubs.get(hub_id)

    def find_all(self, *, store_id: UUID | None | AnyStore) -> list[Hub]:
        if store_id is ANY_STORE:
            return list(self.hubs.values())
        # `None` 은 필터 없음이 아니라 store_id IS NULL 이다.
        return [h for h in self.hubs.values() if h.store_id == store_id]

    # -- U --

    def update(
        self,
        *,
        store_id: UUID | None,
        hub_id: UUID,
        mutate: Callable[[Hub], None],
    ) -> Hub:
        hub = self.hubs.get(hub_id)
        # `store_id=None` arm 은 "아직 미등록인 허브만" 이다(IS NULL).
        if hub is None or hub.store_id != store_id:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
        # 사본에 콜백을 먹이고 성공했을 때만 저장한다 — 콜백이 예외를 내면 실 어댑터는
        # 트랜잭션이 롤백돼 저장소가 안 더러워진다.
        draft = hub.model_copy(deep=True)
        mutate(draft)
        # `hubs.updated_at` 은 실 어댑터가 DB 시계(`now()`)로 덮어쓴다 — 콜백이 엔티티
        # 메서드에 준 `now` 는 그 컬럼에 안 닿는다(하트비트와 같은 시계를 쓰기 위해서다).
        # fake 도 같은 자리에서 자기 시계로 덮어써 그 성질을 감추지 않는다.
        draft.updated_at = datetime.now(timezone.utc)
        self.hubs[hub_id] = draft
        return draft


# ---------------------------------------------------------------------------
# FakeDeviceLedgerRepository
# ---------------------------------------------------------------------------


class FakeDeviceLedgerRepository(DeviceRepository):
    """기기 대장(`devices`) 포트의 대역. **위 `FakeDeviceRepository` 와 다른 물건이다.**

    이름이 헷갈리는 것은 어휘가 겹쳐서다 — 저쪽은 `AirconRepository`(+`DeviceQueries`)를
    겸하는 **배치·에어컨** 대역이고, 이쪽은 `register`(대장 등록)의 대장이다. 슬롯 이름이
    `find`/`update`/`create`/`delete` 로 정면충돌하므로 한 클래스로 겸할 수 없다 —
    실 포트를 엔티티별로 가른 것과 같은 벽이다(그 클래스 docstring).

    NOTE **`Protocol` 은 명시 상속해도 미구현 슬롯을 abstract 로 안 잡는다**(실측). 포트에
    슬롯이 늘면 이 클래스는 **조용히 통과**하고, 그것을 실제로 부르는 테스트가 나올 때
    `AttributeError` 로 늦게 터진다. 그래서 여섯 슬롯을 **손으로 다 세운다** — 게이트가
    오늘 쓰는 것은 `find` 하나지만, 절반만 세우면 그 사실이 이 파일 어디에도 안 남는다.
    슬롯이 다 서 있는지는 `isinstance(…, DeviceRepository)` 로 잰다
    (`tests/unit/test_device_repository_contract.py`).

    상태는 canonical MAC 문자열 → `Device` 다. 키가 값객체가 아닌 이유는 테스트 본문이
    `ledger.devices["AA:BB:CC:DD:EE:00"]` 로 심기 때문이다 — 값객체는 조회 인자로만 온다.
    """

    def __init__(self):
        self.devices: dict[str, Device] = {}
        # 삭제 규칙(`PostgresDeviceRepository.delete`)을 흉내 내기 위한 최소 상태다 —
        # 실물은 nodes·sensor_readings·device_commands 세 테이블을 보지만, 이 대역은
        # 그 판정에 필요한 축 둘만 든다: 그 MAC 이 노드로서 어느 허브에 배치돼 있는가
        # (`None` 이면 뗀 노드 = 창고), 그리고 이력을 남겼는가.
        self.node_hub_by_mac: dict[str, Optional[UUID]] = {}
        self.node_history_macs: set[str] = set()

    # -- C --

    def create(self, device: Device) -> Device:
        self.devices[device.mac_address.value] = device
        return device

    # -- R --

    def find(self, *, mac_address: MacAddress, for_update: bool = False) -> Optional[Device]:
        # `for_update` 는 dict 대역에 잠글 것이 없어 무시한다 — 받는 것 자체가 계약이다.
        return self.devices.get(mac_address.value)

    def find_by(self, *, serial_no: str, for_update: bool = False) -> Optional[Device]:
        for device in self.devices.values():
            if device.serial_no is not None and device.serial_no == serial_no:
                return device
        return None

    def find_all(self, *, mac_addresses: list[MacAddress] | Unset = UNSET) -> list[Device]:
        if mac_addresses is UNSET:
            return list(self.devices.values())
        return [self.devices[mac.value] for mac in mac_addresses if mac.value in self.devices]

    # -- U --

    def update(self, *, mac_address: MacAddress, mutate: Callable[[Device], None]) -> Device:
        device = self.devices.get(mac_address.value)
        # 실 어댑터와 **같은 시점에** 404 를 낸다(잠그는 SELECT 자리).
        if device is None:
            raise AppException(DeviceErrorCode.DEVICE_NOT_FOUND)
        # 사본에 콜백을 먹이고 성공했을 때만 저장한다 — 콜백이 예외를 내면 실 어댑터는
        # 트랜잭션이 롤백돼 저장소가 안 더러워진다.
        draft = device.model_copy(deep=True)
        mutate(draft)
        self.devices[mac_address.value] = draft
        return draft

    # -- D --

    def delete(self, *, mac_address: MacAddress) -> None:
        """실물의 삭제 규칙을 흉내 낸다 — 뗀 노드(이력 없음)는 함께 지우고, 이력이
        있으면 거절하고, 배치(hub_id 가 참) 중이면 `DEVICE_DEPLOYED` 로 거절한다.
        """
        mac = mac_address.value
        if mac not in self.devices:
            raise AppException(DeviceErrorCode.DEVICE_NOT_FOUND)
        if mac in self.node_hub_by_mac:
            if self.node_hub_by_mac[mac] is not None:
                raise AppException(DeviceErrorCode.DEVICE_DEPLOYED)
            if mac in self.node_history_macs:
                raise AppException(DeviceErrorCode.DEVICE_HAS_HISTORY)
            del self.node_hub_by_mac[mac]
        del self.devices[mac]


# ---------------------------------------------------------------------------
# FakeZoneRepository
# ---------------------------------------------------------------------------


class FakeZoneRepository(ZoneRepository):
    """존(`zones`) 정본 포트의 대역.

    NOTE **`Protocol` 은 명시 상속해도 미구현 슬롯을 abstract 로 안 잡는다**(실측). 포트에
    슬롯이 늘면 이 클래스는 **조용히 통과**하고, 그것을 실제로 부르는 테스트가 나올 때
    `AttributeError` 로 늦게 터진다. 그래서 다섯 슬롯을 **손으로 다 세운다** — 도메인 서비스
    (`ZoneService`)가 쓰는 것은 `create`·`find_all` 둘뿐이지만, 쓰는 것만 세우면 그 사실이
    이 파일 어디에도 안 남는다(나머지 셋은 창구가 직접 부른다). 슬롯이 다 서 있는지는
    `isinstance(…, ZoneRepository)` 로 잰다
    (`tests/unit/test_zone_repository_contract.py`).

    **부재를 예외가 아니라 값으로 말한다** — 실 어댑터와 같다. 그것이 한시적이라서가 아니라
    부재를 어휘로 옮기는 자리가 한 층 위(창구)라서다(포트 docstring). 그 선택이 뒤집혀
    실물이 예외로 접히는 날, 이 대역도 같은 판에서 함께 접혀야 한다.

    상태는 `zone_id → Zone` 하나뿐이다. **배정을 따로 안 든다** — 실물이 `aircons.zone_id`
    하나로 배정을 표현하므로 이 대역도 에어컨 dict 를 **공유해서 읽고 쓴다**
    (`FakeDeviceRepository.aircons` 와 같은 객체다. `FakeHubRepository`·`FakeNodeRepository`
    가 같은 모양이다). 두 벌로 들면 배정이 한쪽만 움직여 테스트가 실물과 다른 세상을 본다 —
    붙이고 떼는 것은 `AirconRepository.update` 를 타므로 그쪽이 정본이고, 여기서 그 dict 를
    읽는 것은 `delete` 의 배정 해제 하나다.
    """

    def __init__(self, aircons: Optional[dict[UUID, Aircon]] = None):
        self.zones: dict[UUID, Zone] = {}
        # 에어컨 대역과 **공유하는** dict. 안 주면 빈 것으로 서므로 존만 쓰는 테스트는
        # 그대로 돌고, 배정을 보는 테스트는 `FakeDeviceRepository.aircons` 를 꽂는다.
        self.aircons: dict[UUID, Aircon] = {} if aircons is None else aircons

    # -- C --

    def create(self, zone: Zone) -> Zone:
        self.zones[zone.id] = zone
        return zone

    # -- R --

    def find(self, *, store_id: UUID, zone_id: UUID, for_update: bool = False) -> Optional[Zone]:
        # `for_update` 는 dict 대역에 잠글 것이 없어 무시한다 — 받는 것 자체가 계약이다.
        zone = self.zones.get(zone_id)
        if zone is None or zone.store_id != store_id:
            return None
        return zone

    def find_all(self, *, store_id: UUID) -> list[Zone]:
        # 실물과 같은 정렬(생성순). 접힌 존도 포함한다.
        return sorted(
            (zone for zone in self.zones.values() if zone.store_id == store_id),
            key=lambda zone: zone.created_at,
        )

    # -- U --

    def update(self, *, store_id: UUID, zone_id: UUID, mutate: Callable[[Zone], None]) -> Optional[Zone]:
        zone = self.find(store_id=store_id, zone_id=zone_id)
        if zone is None:
            return None
        # 사본에 콜백을 먹이고 성공했을 때만 저장한다 — 콜백이 예외를 내면 실 어댑터는
        # 트랜잭션이 롤백돼 저장소가 안 더러워진다.
        draft = zone.model_copy(deep=True)
        mutate(draft)
        self.zones[zone_id] = draft
        return draft

    # -- D --

    def delete(self, *, store_id: UUID, zone_id: UUID) -> bool:
        if self.find(store_id=store_id, zone_id=zone_id) is None:
            return False
        # 실물과 같은 순서 — 배정을 먼저 풀고 행을 지운다(FK 의존 순서). 엔티티 메서드를
        # 실제로 먹인다: 대입을 손으로 흉내내면 그 전이가 사라져도 여기가 안 빨개진다.
        for aircon_id, aircon in list(self.aircons.items()):
            if aircon.zone_id == zone_id:
                released = aircon.model_copy(deep=True)
                released.leave_zone()
                self.aircons[aircon_id] = released
        del self.zones[zone_id]
        return True


# ---------------------------------------------------------------------------
# FakeZoneScheduleChangeRepository
# ---------------------------------------------------------------------------


class FakeZoneScheduleChangeRepository:
    """시간표 변경 이력 포트의 대역 — 남기기 · 묶음 조회 · 마지막 묶음 · 쿨다운 시각 넷.

    실물처럼 **저장된 차례**로 마지막 묶음을 고른다. 시각으로 고르지 않는 것은 이 대역이
    같은 `now` 로 여러 묶음을 받아도 차례가 정해져야 확장의 409 를 잴 수 있어서다.

    소비자가 둘이 되어(확장 창구와 시간표 저장 창구) 이 파일로 올라왔다 —
    한 파일에 두면 다른 파일이 자기 대역을 또 세우고, 그때 *"마지막 묶음"* 규약이 두 벌이
    된다.
    """

    def __init__(self, changes: list[ZoneScheduleChange] | None = None):
        self.changes: list[ZoneScheduleChange] = list(changes or [])

    @staticmethod
    def _sort_key(change: ZoneScheduleChange) -> tuple[int, time]:
        """정렬 좌표 — 좌표 두 벌 중 **있는 쪽**을 센다.

        NOTE 실물이 `coalesce(after_*, before_*)` 로 같은 규약을 쓴다
        (`postgres_zone_schedule_change_repository._coordinate_weekday`). 한쪽만 보면
        생성(before 없음)·삭제(after 없음) 갈래가 NULL 로 몰려 묶음 안의 차례가 좌표 순이
        아니게 된다. 엔티티 검증기가 둘 다 비는 행을 막으므로 여기서 `None` 은 안 나온다.
        """
        coordinate = change.after_coordinate or change.before_coordinate
        assert coordinate is not None  # 엔티티 검증기가 보장한다
        return coordinate

    def record(self, *, changes: list[ZoneScheduleChange]) -> list[ZoneScheduleChange]:
        self.changes.extend(changes)
        return list(changes)

    def find_by_group(self, *, store_id: UUID, group_id: UUID) -> list[ZoneScheduleChange]:
        found = [
            change for change in self.changes if change.group_id == group_id and change.store_id == store_id
        ]
        return sorted(found, key=self._sort_key)

    def find_latest_group(self, *, zone_id: UUID) -> list[ZoneScheduleChange]:
        owned = [change for change in self.changes if change.zone_id == zone_id]
        if not owned:
            return []
        latest_group_id = owned[-1].group_id
        found = [change for change in owned if change.group_id == latest_group_id]
        return sorted(found, key=self._sort_key)

    def find_last_feedback_adjusted_at(self, *, zone_id: UUID) -> datetime | None:
        """마지막 묶음에서 거르지 **않는다** — 실물처럼 이력 전체에서 어휘로 고른다.

        마지막 묶음이 운영자 것이면 그 앞의 피드백이 그 목록에 없다. 대역이 거기서 답하면
        쿨다운이 대역에서만 풀린다.
        """
        return max(
            (
                change.created_at
                for change in self.changes
                if change.zone_id == zone_id and change.cause in FEEDBACK_CAUSES
            ),
            default=None,
        )


# ---------------------------------------------------------------------------
# FakeZoneScheduleRepository
# ---------------------------------------------------------------------------


class FakeZoneScheduleRepository(ZoneScheduleRepository):
    """시간표 포트의 대역 — 행 단위 C/U/D. 경계 판정을 **존 대역에 물어서** 본다.

    실물은 `zone_schedules` 에 `store_id` 가 없어(D3) 매장 경계를 `zones` 조인으로 건다.
    여기서 그 조인을 대신하는 것이 `zones` 대역 조회다 — 두 벌로 들면 남의 매장 존에
    저장하는 경로가 대역에서만 초록이 된다.

    **부재는 값, 좌표 충돌은 `ValueError`** 다(포트 docstring). 존이 없거나 남의 매장 것이면
    `create` 가 `None`·`delete` 가 `False`·`update` 가 `None` 이고, 이미 찬 좌표에 세우거나
    그리로 옮기면 `ValueError` 다. 그 둘을 뭉개면 창구의 404/400 갈림이 대역 밑에서만
    성립하는 판정이 된다.

    **행을 제자리에서 안 고친다.** `update` 는 콜백이 돌려준 **새 인스턴스**로 원소를 갈아
    끼운다(S3 — `ZoneSchedule` 이 `frozen=True` 라 대입 자체가 없다) — 실물이 잠근 행을
    복원해 통짜로 되쓰는 것과 같은 모양이고, 되감기 대역
    (`test_zone_schedule_usecases.RecordingUnitOfWork`)이 뜬 스냅숏이 손에 쥔 옛 엔티티를
    그대로 지켜 준다.

    소비자가 둘이 되어(시간표 저장 창구와 **존 생성 창구**) 이 파일로 올라왔다 — 존을 열면
    이레의 `00:00` 전환점이 함께 서므로 존 창구 테스트도 이 대역을 쓴다.
    """

    def __init__(self, zones: FakeZoneRepository):
        self.zones = zones
        self.schedules: dict[UUID, list[ZoneSchedule]] = {}

    def find_all(self, *, store_id: UUID, zone_id: UUID) -> list[ZoneSchedule]:
        if not self._visible(store_id, zone_id):
            return []
        rows = self.schedules.get(zone_id, [])
        return [row.model_copy() for row in self._sorted(rows)]

    def create(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        schedule: ZoneSchedule,
        mutate=None,
    ) -> Optional[ZoneSchedule]:
        if not self._visible(store_id, zone_id):
            return None
        rows = self.schedules.setdefault(zone_id, [])
        if self._index_of(rows, schedule.iso_weekday, schedule.at) is not None:
            raise ValueError(f"{schedule.iso_weekday}요일 {schedule.at} 에 전환점이 이미 있습니다")
        # 세울 값을 락 안에서 정하는 호출자를 위한 자리 — 시간표 편집은 안 넘긴다. 콜백은
        # 검증을 마친 **새 인스턴스**를 돌려준다(S3 — `frozen=True` 라 제자리 대입이 없다).
        if mutate is not None:
            schedule = mutate(schedule)
        # 좌표의 존 축은 인자가 정한다 — 엔티티가 든 값을 읽으면 잠근 존 밖으로 행이 저장된다.
        stored = schedule.model_copy(update={"zone_id": zone_id})
        rows.append(stored)
        return stored.model_copy()

    def update(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        iso_weekday: int,
        at: time,
        mutate: Callable[[ZoneSchedule], ZoneSchedule],
    ) -> Optional[ZoneSchedule]:
        if not self._visible(store_id, zone_id):
            return None
        rows = self.schedules.setdefault(zone_id, [])
        locked = self._index_of(rows, iso_weekday, at)
        if locked is None:
            return None
        # 콜백이 값 규칙을 어기면 여기서 터진다(새 인스턴스 구성이 거절한다, S3) — 실물도
        # UPDATE 를 발행하기 전이라 남는 것이 없다.
        draft = mutate(rows[locked].model_copy())
        moved = (draft.iso_weekday, draft.at) != (iso_weekday, at)
        if moved and self._index_of(rows, draft.iso_weekday, draft.at) is not None:
            raise ValueError(f"{draft.iso_weekday}요일 {draft.at} 에 전환점이 이미 있습니다")
        rows[locked] = draft
        return draft.model_copy()

    def delete(self, *, store_id: UUID, zone_id: UUID, iso_weekday: int, at: time) -> Optional[ZoneSchedule]:
        if not self._visible(store_id, zone_id):
            return None
        rows = self.schedules.get(zone_id, [])
        found = self._index_of(rows, iso_weekday, at)
        if found is None:
            return None
        removed = rows[found]
        del rows[found]
        # 지운 행을 되읽어 준다 — 실물의 `RETURNING` 자리다. 창구가 이력의 `before_c` 를
        # 여기서만 얻으므로, 대역이 값을 안 내면 그 계약이 대역 밑에서 사라진다.
        return removed.model_copy()

    def _visible(self, store_id: UUID, zone_id: UUID) -> bool:
        return self.zones.find(store_id=store_id, zone_id=zone_id) is not None

    @staticmethod
    def _index_of(rows: list[ZoneSchedule], iso_weekday: int, at: time) -> Optional[int]:
        # 값이 같은 엔티티가 둘일 수 있으므로 `list.index` 가 아니라 좌표로 자리를 찾는다.
        for position, row in enumerate(rows):
            if (row.iso_weekday, row.at) == (iso_weekday, at):
                return position
        return None

    @staticmethod
    def _sorted(schedules: list[ZoneSchedule]) -> list[ZoneSchedule]:
        return sorted(schedules, key=lambda schedule: (schedule.iso_weekday, schedule.at))


# ---------------------------------------------------------------------------
# FakeUnitOfWork
# ---------------------------------------------------------------------------


class FakeUnitOfWork:
    """`UnitOfWork` 포트의 대역 — **중첩 거절만** 실물과 같게 흉내낸다.

    커밋/롤백은 흉내낼 것이 없다. fake 저장소는 dict 를 즉시 바꾸므로 되돌릴 트랜잭션이
    없고, 그것을 있는 척하면 "블록 안에서 예외가 나면 아무것도 안 남는다"가 fake 밑에서만
    참인 계약이 된다 — 실 어댑터의 롤백을 재는 자리는 실 DB 통합 테스트다.

    **중첩 거절은 흉내낸다.** 그게 이 포트가 실제로 지는 유일한 런타임 판정이고
    (`SqlAlchemyUnitOfWork.__enter__` 의 `RuntimeError`), 두 서비스가 각자 블록을 여는
    조합은 배선으로 언제든 생긴다. 대역이 조용히 통과하면 프로덕션에서만 터진다.
    """

    def __init__(self):
        self.entered = 0
        self._open = False

    def __enter__(self) -> "FakeUnitOfWork":
        if self._open:
            raise RuntimeError("UnitOfWork 가 이미 열려 있다. 중첩은 허용하지 않는다.")
        self._open = True
        self.entered += 1
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self._open = False
        # 예외를 삼키지 않는다 — None 반환(실물과 같다).


# ---------------------------------------------------------------------------
# FakeStoreQueries
# ---------------------------------------------------------------------------


class FakeStoreQueries(StoreQueries):
    """매장 존재 판정과 에어컨 스냅샷만 채우는 fake — 조회 포트 `StoreQueries` 의 두 자리다.

    2026-08-01 항목 7 전까지 이 자리는 `FakeStoreRepository(StoreRepository)` 였다.
    `store_exists` 가 정본에서 조회 갈래로 갔으므로 fake 도 따라간다 — 실물이 조회
    포트를 받는데 fake 가 정본 포트를 흉내내면, "이 서비스가 어느 계약을 쓰는가"를
    시그니처가 말한다는 전제가 테스트에서만 깨진다.

    행 내용을 안 들고 `set[UUID]` 만 든다 — 그게 이 슬롯의 계약이다(엔티티를 세우면
    재구성 실패가 새 실패 모드로 붙는다는 것이 `find` 를 안 연 이유다).
    """

    def __init__(self):
        self.stores: set[UUID] = set()
        # 에어컨별 최신 리딩. 심지 않으면 빈 목록이라 이 자리를 안 쓰는 테스트는 그대로다.
        self.aircon_snapshots: list[StoreAirconSnapshotView] = []
        # 스냅샷을 몇 번 물었나 — 한 화면을 그리는 데 이 문장이 둘이 되는 것을 재는 자리다.
        self.snapshot_calls = 0

    def exists(self, store_id: UUID) -> bool:
        return store_id in self.stores

    def list_store_aircon_snapshots(self, store_id: str) -> list[StoreAirconSnapshotView]:
        # 실물과 같은 계약이라 **문자열** 매장을 받는다(`StoreQueries` 시그니처). 이 대역은
        # 매장 축으로 안 가르므로 심은 것을 그대로 낸다 — 한 테스트가 두 매장을 함께 재는
        # 자리가 아직 없다.
        self.snapshot_calls += 1
        return list(self.aircon_snapshots)


# ---------------------------------------------------------------------------
# Factory functions
# ---------------------------------------------------------------------------


def make_hub(store_id=None, mac_address="AA:BB:CC:DD:EE:00", name="테스트 허브", **overrides) -> Hub:
    now = datetime.now(timezone.utc)
    fields = {
        "id": uuid4(),
        "store_id": store_id,
        "mac_address": mac_address,
        "name": name,
        "firmware_version": "1.0.0",
        "last_seen_at": now,
        "created_at": now,
        "updated_at": now,
    }
    fields.update(overrides)
    return Hub(**fields)


def make_node(
    hub_id, aircon_id=None, node_type="SENSOR_NODE", mac_address="AA:BB:CC:DD:EE:01", **overrides
) -> Node:
    now = datetime.now(timezone.utc)
    fields = {
        "id": uuid4(),
        "hub_id": hub_id,
        "aircon_id": aircon_id,
        "node_type": node_type,
        "mac_address": mac_address,
        "firmware_version": "1.0.0",
        "last_seen_at": now,
        "created_at": now,
        "updated_at": now,
    }
    fields.update(overrides)
    return Node(**fields)


def make_device(mac_address="AA:BB:CC:DD:EE:00", device_type="HUB", **overrides) -> Device:
    """대장 한 줄. **팩토리 인자가 `provision` 이 아닌 이유는 PK 가 자연키라서다**(엔티티).

    `retired_at=…` 을 넘기면 폐기된 물건이 된다 — `announce` 게이트의 두 번째 거부 갈래를
    세우는 자리다.
    """
    now = datetime.now(timezone.utc)
    fields = {
        "mac_address": mac_address,
        "device_type": device_type,
        "created_at": now,
        "updated_at": now,
    }
    fields.update(overrides)
    return Device(**fields)


def make_aircon(
    store_id, name="홀 에어컨", brand="WINIA", protocol="TCL112AC", rated_kw=Decimal("2.5"), **overrides
) -> Aircon:
    now = datetime.now(timezone.utc)
    fields = {
        "id": uuid4(),
        "store_id": store_id,
        "name": name,
        "brand": brand,
        "protocol": protocol,
        "rated_kw": rated_kw,
        "status": "ACTIVE",
        "created_at": now,
        "updated_at": now,
    }
    fields.update(overrides)
    return Aircon(**fields)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def fake_repo() -> FakeDeviceRepository:
    return FakeDeviceRepository()


@pytest.fixture
def fake_hub_repo(fake_repo) -> FakeHubRepository:
    """Hub 정본 포트 fake — `fake_repo` 와 **같은 dict 를 공유**한다(사본 아님)."""
    return FakeHubRepository(fake_repo)


@pytest.fixture
def fake_node_repo(fake_repo) -> FakeNodeRepository:
    """Node 정본 포트 fake — `fake_repo` 와 **같은 dict 를 공유**한다(사본 아님)."""
    return FakeNodeRepository(fake_repo)


@pytest.fixture
def fake_store_queries() -> FakeStoreQueries:
    return FakeStoreQueries()


@pytest.fixture
def fake_zone_repo(fake_repo) -> FakeZoneRepository:
    """Zone 정본 포트 fake — 배정을 보는 쪽이라 `fake_repo` 와 **같은 aircons dict 를 공유**한다.

    실물의 배정도 `aircons.zone_id` 한 칸이라 두 대역이 그 한 칸을 함께 본다
    (`fake_hub_repo`·`fake_node_repo` 와 같은 모양).
    """
    return FakeZoneRepository(fake_repo.aircons)


@pytest.fixture
def aircon_service(fake_repo, fake_store_queries) -> AirconService:
    return AirconService(
        aircon_repository=fake_repo,
        device_queries=fake_repo,
        store_queries=fake_store_queries,
    )


@pytest.fixture
def node_service(fake_repo, fake_hub_repo, fake_node_repo) -> NodeService:
    # 세 fake 가 같은 내부 dict 를 공유하므로 "하나를 심으면 다른 쪽이 본다"는 지금
    # 동작이 유지된다 — 갈린 것은 슬롯 이름이 부딪히는 포트 면뿐이다.
    return NodeService(
        node_repository=fake_node_repo,
        aircon_repository=fake_repo,
        hub_repository=fake_hub_repo,
        pairing_service=PairingService(),
    )


@pytest.fixture
def fake_unit_of_work() -> FakeUnitOfWork:
    return FakeUnitOfWork()


@pytest.fixture
def hub_service(
    fake_repo, fake_hub_repo, fake_node_repo, fake_store_queries, fake_unit_of_work
) -> HubService:
    return HubService(
        hub_repository=fake_hub_repo,
        node_repository=fake_node_repo,
        device_queries=fake_repo,
        store_queries=fake_store_queries,
        unit_of_work=fake_unit_of_work,
    )


@pytest.fixture
def fake_device_ledger() -> FakeDeviceLedgerRepository:
    """기기 대장 fake — `fake_repo`(배치·에어컨 상태)와 **다른 상태를 든다.**

    물건과 배치는 실제로 다른 테이블이고 서로를 유도하지 않는다: 대장에만 있는 물건(창고)이
    정상 상태다. 여기서 dict 를 공유하면 그 사실이 fake 밑에서만 사라진다.
    """
    return FakeDeviceLedgerRepository()


@pytest.fixture
def registry_gate(fake_device_ledger) -> RegistryGateService:
    return RegistryGateService(fake_device_ledger)


@pytest.fixture
def device_assignment_service(fake_node_repo, fake_hub_repo, registry_gate) -> DeviceAssignmentService:
    return DeviceAssignmentService(
        hub_repository=fake_hub_repo,
        node_repository=fake_node_repo,
        registry_gate=registry_gate,
    )


@pytest.fixture
def hub_whitelist_service(fake_node_repo, fake_hub_repo) -> HubWhitelistService:
    from app.core.domain.services.device.command_dispatch_service import CommandDispatchService

    # 기록은 버려지는 장부와 큐에 남는다(호출 여부만 필요할 때).
    return HubWhitelistService(
        fake_node_repo,
        fake_hub_repo,
        command_number_service=make_command_number_service(),
        command_dispatch_service=CommandDispatchService(
            device_command_repository=FakeDeviceCommandRepository(), job_queue=FakeJobQueue()
        ),
    )


@pytest.fixture
def node_placement_service(fake_node_repo, registry_gate, hub_whitelist_service) -> NodePlacementService:
    return NodePlacementService(
        node_repository=fake_node_repo,
        registry_gate=registry_gate,
        hub_whitelist_service=hub_whitelist_service,
    )


# ---------------------------------------------------------------------------
# Fixtures — new usecases
# ---------------------------------------------------------------------------


@pytest.fixture
def delete_aircon_usecase(aircon_service):
    from app.core.application.device import DeleteAirconUsecase

    return DeleteAirconUsecase(aircon_service)


@pytest.fixture
def update_aircon_usecase(aircon_service):
    from app.core.application.device import UpdateAirconUsecase

    return UpdateAirconUsecase(aircon_service)


@pytest.fixture
def pair_nodes_with_aircon_usecase(node_service):
    from app.core.application.device import PairNodesWithAirconUsecase

    return PairNodesWithAirconUsecase(node_service, PairingService())


@pytest.fixture
def create_aircon_usecase(aircon_service):
    from app.core.application.device import CreateAirconUsecase

    return CreateAirconUsecase(aircon_service)


@pytest.fixture
def list_aircons_with_nodes_usecase(aircon_service):
    from app.core.application.device import ListAirconsWithNodesUsecase

    return ListAirconsWithNodesUsecase(aircon_service)


@pytest.fixture
def get_aircon_detail_usecase(aircon_service):
    from app.core.application.device import GetAirconDetailUsecase

    return GetAirconDetailUsecase(aircon_service)


@pytest.fixture
def unpair_node_from_aircon_usecase(node_service):
    from app.core.application.device import UnpairNodeFromAirconUsecase

    return UnpairNodeFromAirconUsecase(node_service)


@pytest.fixture
def list_hubs_usecase(hub_service):
    from app.core.application.device import ListHubsUsecase

    return ListHubsUsecase(hub_service)


@pytest.fixture
def assign_hub_usecase(hub_service):
    from app.core.application.device import AssignHubUsecase

    return AssignHubUsecase(hub_service)


@pytest.fixture
def get_hub_detail_usecase(hub_service):
    from app.core.application.device import GetHubDetailUsecase

    return GetHubDetailUsecase(hub_service)


@pytest.fixture
def unassign_hub_usecase(hub_service):
    from app.core.application.device import UnassignHubUsecase

    return UnassignHubUsecase(hub_service)


@pytest.fixture
def list_unassigned_nodes_usecase(node_service):
    from app.core.application.device import ListUnassignedNodesUsecase

    return ListUnassignedNodesUsecase(node_service)


@pytest.fixture
def list_unassigned_hubs_usecase(hub_service):
    from app.core.application.device import ListUnassignedHubsUsecase

    return ListUnassignedHubsUsecase(hub_service)


class FakeDeviceCommandRepository:
    """명령 장부 대역 — 넣은 행을 id 로 들고, `find` · `update` 가 같은 객체를 본다."""

    def __init__(self) -> None:
        self.rows: dict = {}

    def create(self, command):
        self.rows[command.id] = command
        return command

    def find(self, command_id, *, for_update: bool = False):
        return self.rows.get(command_id)

    def update(self, command_id, mutate):
        row = self.rows[command_id]
        mutate(row)
        return row

    @property
    def created(self) -> list:
        return list(self.rows.values())


class FakeJobQueue:
    """작업 큐 대역 — 넣은 작업을 리스트에 쌓는다. `fail` 이면 넣기를 거부한다."""

    def __init__(self, fail: bool = False) -> None:
        self.jobs: list = []
        self.fail = fail

    async def enqueue(self, job) -> None:
        if self.fail:
            raise RuntimeError("job queue down")
        self.jobs.append(job)


@pytest.fixture
def fake_device_command_repo() -> FakeDeviceCommandRepository:
    return FakeDeviceCommandRepository()


@pytest.fixture
def fake_job_queue() -> FakeJobQueue:
    return FakeJobQueue()


@pytest.fixture
def send_device_setting_usecase(hub_service, node_service, fake_device_command_repo, fake_job_queue):
    from app.core.application.device.commands.send_device_setting_usecase import SendDeviceSettingUsecase
    from app.core.domain.services.device.command_dispatch_service import CommandDispatchService

    # 설정 여섯이 이 유스케이스 하나로 간다. 기록은 `fake_device_command_repo`, 넘긴 작업은
    # `fake_job_queue` 에 남는다. `node_service` 는 보내기 전에 「그 허브의 노드인가」를 묻는 문이다.
    return SendDeviceSettingUsecase(
        hub_service=hub_service,
        node_service=node_service,
        command_number_service=make_command_number_service(),
        command_dispatch_service=CommandDispatchService(
            device_command_repository=fake_device_command_repo, job_queue=fake_job_queue
        ),
    )


# ── MessageQueue 포트의 테스트 대역 ───────────────────────────────────────────
# 리스트 하나로 SQS 의 약속(넣은 순서 · visibility · 지우기)을 흉내 낸다. 어댑터가 진짜 그 약속을
# 지키는지는 tests/integration 이 ElasticMQ 로 같은 계약 테스트를 돌려 잰다.


@dataclass
class _QueueEntry:
    body: str
    handle: str
    received_count: int = 0
    invisible_until: float = 0.0  # 이 시각(단조 시계 기준)까지는 `dequeue` 에 보이지 않는다


class FakeMessageQueue(MessageQueue):
    def __init__(
        self, visibility_seconds: float = 30.0, monotonic: Callable[[], float] = time_monotonic
    ) -> None:
        # 단조 시계를 주입받아 visibility 만료를 sleep 없이 잰다. 도메인 시각(now)이 아니다.
        self.visibility_seconds = visibility_seconds
        self.monotonic = monotonic
        self.entries: list[_QueueEntry] = []
        # 어느 스레드에서 불려도 되게 리스트 하나를 락 하나로 감싼다.
        self.lock = threading.Lock()

    def enqueue(self, bodies: list[str]) -> list[int]:
        with self.lock:
            self.entries.extend(_QueueEntry(body=body, handle=uuid4().hex) for body in bodies)
        return []

    def dequeue(self, max_messages: int, wait_seconds: int) -> list[QueueMessage]:
        # NOTE: `wait_seconds` 는 쓰지 않는다 — 기다리지 않고 바로 돌려준다.
        now = self.monotonic()
        taken: list[QueueMessage] = []
        with self.lock:
            for entry in self.entries:
                if len(taken) >= max_messages:
                    break
                if entry.invisible_until > now:
                    continue
                entry.received_count += 1
                entry.invisible_until = now + self.visibility_seconds
                taken.append(
                    QueueMessage(body=entry.body, handle=entry.handle, received_count=entry.received_count)
                )
        return taken

    def complete(self, handles: list[str]) -> None:
        to_delete = set(handles)
        with self.lock:
            self.entries = [entry for entry in self.entries if entry.handle not in to_delete]


class _NoStoredNumbers:
    """`latest_cmd_ids` 대역 — DB 에 남은 번호가 없다."""

    def latest_cmd_ids(self, hub_macs) -> dict[str, int]:
        return {}


def make_command_number_service(seed_source=None) -> CommandNumberService:
    """메모리 캐시를 쥔 진짜 번호 서비스. 시드를 안 주면 허브마다 1 부터 매긴다."""
    return CommandNumberService(
        cache=InMemoryCache(), device_command_log_repository=seed_source or _NoStoredNumbers()
    )
