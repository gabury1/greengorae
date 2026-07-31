from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID, uuid4

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.ports.contracts.composite import AirconWithNodesView, HubWithNodesView
from app.core.ports.repositories.aircon_repository import AirconRepository
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository
from app.core.ports.repositories.store_repository import StoreRepository
from app.core.ports.contracts.command import Command, CommandEnvelope
from app.core.domain.services.device.aircon_service import AirconService
from app.core.domain.services.device.node_service import NodeService
from app.core.domain.services.device.hub_service import HubService
from app.core.domain.services.device.device_registration_service import DeviceRegistrationService
from app.core.domain.services.device.node_config_service import NodeConfigService


# ---------------------------------------------------------------------------
# FakeDeviceRepository
# ---------------------------------------------------------------------------


class FakeDeviceRepository(AirconRepository, HubRepository, NodeRepository):
    """정본 포트 셋(+ DeviceQueries)을 한 클래스가 겸한다.

    정본 포트가 엔티티별로 갈렸지만 fake 는 쪼개지 않는다 — 7개 테스트 파일이
    `.hubs`/`.nodes`/`.aircons`/`._hub_mac_index` 내부 dict 를 직접 조작하고 있어,
    셋으로 나누면 검증 내용과 무관한 본문 수정이 대량 발생한다. 한 인스턴스를 여러
    생성자 인자에 꽂으면 픽스처 배선만 바뀌고 테스트 본문은 그대로다. 이 fake 는
    이미 DeviceQueries 3메서드까지 겸하고 있어 "한 fake 가 여러 포트를 만족한다"는
    선례가 서 있다(오리타이핑, isinstance 검사 없음).
    """

    def __init__(self):
        self.hubs: dict[UUID, Hub] = {}
        self.nodes: dict[UUID, Node] = {}
        self.aircons: dict[UUID, Aircon] = {}
        self._hub_mac_index: dict[str, UUID] = {}

    # -- Hub --

    def upsert_hub(
        self,
        mac_address: str,
        name: str,
        firmware_version: str,
        status=DeviceStatus.ONLINE,
    ) -> Hub:
        now = datetime.now(timezone.utc)
        if mac_address in self._hub_mac_index:
            hub_id = self._hub_mac_index[mac_address]
            hub = self.hubs[hub_id]
            # 저장소는 도메인이 결정한 status를 반영만 한다(실 repo와 동형).
            hub = hub.model_copy(update={"status": status, "last_seen_at": now, "updated_at": now})
            self.hubs[hub_id] = hub
            return hub
        hub_id = uuid4()
        hub = Hub(
            id=hub_id,
            store_id=None,
            name=name,
            mac_address=mac_address,
            firmware_version=firmware_version,
            status=status,
            last_seen_at=now,
            created_at=now,
            updated_at=now,
        )
        self.hubs[hub_id] = hub
        self._hub_mac_index[mac_address] = hub_id
        return hub

    def upsert_node(
        self,
        hub_id: UUID,
        mac_address: str,
        node_type: str,
        firmware_version: str,
        status=DeviceStatus.ONLINE,
    ) -> Node:
        now = datetime.now(timezone.utc)
        # Check if node with this mac already exists
        for node in self.nodes.values():
            if node.mac_address == mac_address:
                updated = node.model_copy(
                    update={
                        "hub_id": hub_id,
                        "node_type": node_type,
                        "firmware_version": firmware_version,
                        "status": status,
                        "last_seen_at": now,
                        "updated_at": now,
                    }
                )
                self.nodes[node.id] = updated
                return updated
        node_id = uuid4()
        node = Node(
            id=node_id,
            aircon_id=None,
            hub_id=hub_id,
            mac_address=mac_address,
            node_type=node_type,
            firmware_version=firmware_version,
            status=status,
            last_seen_at=now,
            created_at=now,
            updated_at=now,
        )
        self.nodes[node_id] = node
        return node

    def find_hub(self, store_id: UUID, hub_id: UUID) -> Optional[Hub]:
        hub = self.hubs.get(hub_id)
        if hub and hub.store_id == store_id:
            return hub
        return None

    def find_hub_by_mac(self, mac_address: str) -> Optional[Hub]:
        hub_id = self._hub_mac_index.get(mac_address)
        if hub_id is None:
            return None
        return self.hubs.get(hub_id)

    def find_hub_by_id(self, hub_id: UUID) -> Optional[Hub]:
        return self.hubs.get(hub_id)

    def find_hubs_by_store(self, store_id: UUID) -> list[Hub]:
        return [h for h in self.hubs.values() if h.store_id == store_id]

    def find_hub_with_nodes(self, store_id: UUID, hub_id: UUID) -> Optional[HubWithNodesView]:
        hub = self.find_hub(store_id, hub_id)
        if hub is None:
            return None
        nodes = [n for n in self.nodes.values() if n.hub_id == hub_id]
        return HubWithNodesView(hub=hub, nodes=nodes)

    def update_hub_store(self, hub_id: UUID, store_id: Optional[UUID]) -> None:
        hub = self.hubs.get(hub_id)
        if hub:
            self.hubs[hub_id] = hub.model_copy(
                update={"store_id": store_id, "updated_at": datetime.now(timezone.utc)}
            )

    def update_hub_name(self, hub_id: UUID, name: str) -> None:
        hub = self.hubs.get(hub_id)
        if hub:
            self.hubs[hub_id] = hub.model_copy(
                update={"name": name, "updated_at": datetime.now(timezone.utc)}
            )

    def find_unregistered_hubs(self) -> list[Hub]:
        return [h for h in self.hubs.values() if h.store_id is None]

    def clear_nodes_aircon_by_hub(self, hub_id: UUID) -> int:
        count = 0
        for node_id, node in self.nodes.items():
            if node.hub_id == hub_id and node.aircon_id is not None:
                self.nodes[node_id] = node.model_copy(
                    update={"aircon_id": None, "updated_at": datetime.now(timezone.utc)}
                )
                count += 1
        return count

    # -- Aircon --

    def insert_aircon(
        self,
        store_id: UUID,
        name: str,
        brand: str,
        protocol: str,
        rated_kw: Decimal,
        model: Optional[str] = None,
        install_location: Optional[str] = None,
    ) -> Aircon:
        now = datetime.now(timezone.utc)
        aircon_id = uuid4()
        aircon = Aircon(
            id=aircon_id,
            store_id=store_id,
            name=name,
            brand=brand,
            protocol=protocol,
            rated_kw=rated_kw,
            model=model,
            install_location=install_location,
            status="ACTIVE",
            created_at=now,
            updated_at=now,
        )
        self.aircons[aircon_id] = aircon
        return aircon

    def update_aircon(self, store_id: UUID, aircon_id: UUID, fields: dict) -> Aircon:
        aircon = self.aircons.get(aircon_id)
        if aircon is None or aircon.store_id != store_id:
            raise AppException(DeviceErrorCode.AIRCON_NOT_FOUND)
        data = aircon.model_dump()
        for key in ("name", "brand", "model", "install_location"):
            if key in fields:
                data[key] = fields[key]
        data["updated_at"] = datetime.now(timezone.utc)
        updated = Aircon(**data)
        self.aircons[aircon_id] = updated
        return updated

    def delete_aircon(self, aircon_id: UUID) -> bool:
        return self.aircons.pop(aircon_id, None) is not None

    def find_aircon(self, store_id: UUID, aircon_id: UUID) -> Optional[Aircon]:
        aircon = self.aircons.get(aircon_id)
        if aircon and aircon.store_id == store_id:
            return aircon
        return None

    def find_aircon_by_id(self, aircon_id: UUID) -> Optional[Aircon]:
        return self.aircons.get(aircon_id)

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
        aircon = self.find_aircon(store_id, aircon_id)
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

    # -- Node --

    def find_node(self, node_id: UUID) -> Optional[Node]:
        return self.nodes.get(node_id)

    def find_node_by_aircon_and_type(
        self,
        aircon_id: UUID,
        node_type: str,
    ) -> Optional[Node]:
        for node in self.nodes.values():
            if node.aircon_id == aircon_id and node.node_type == node_type:
                return node
        return None

    def update_node_aircon(self, node_id: UUID, aircon_id: Optional[UUID]) -> None:
        node = self.nodes.get(node_id)
        if node:
            self.nodes[node_id] = node.model_copy(
                update={"aircon_id": aircon_id, "updated_at": datetime.now(timezone.utc)}
            )

    def clear_nodes_by_aircon(self, aircon_id: UUID) -> int:
        count = 0
        for node_id, node in self.nodes.items():
            if node.aircon_id == aircon_id:
                self.nodes[node_id] = node.model_copy(
                    update={"aircon_id": None, "updated_at": datetime.now(timezone.utc)}
                )
                count += 1
        return count

    def find_unassigned_nodes(self, store_id: UUID) -> list[Node]:
        store_hub_ids = {h.id for h in self.hubs.values() if h.store_id == store_id}
        return [n for n in self.nodes.values() if n.aircon_id is None and n.hub_id in store_hub_ids]


# ---------------------------------------------------------------------------
# FakeStoreRepository
# ---------------------------------------------------------------------------


class FakeStoreRepository(StoreRepository):
    def __init__(self):
        self.stores: set[UUID] = set()

    def store_exists(self, store_id: UUID) -> bool:
        return store_id in self.stores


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
def fake_store_repo() -> FakeStoreRepository:
    return FakeStoreRepository()


@pytest.fixture
def aircon_service(fake_repo, fake_store_repo) -> AirconService:
    return AirconService(
        aircon_repository=fake_repo,
        device_queries=fake_repo,
        store_repository=fake_store_repo,
    )


@pytest.fixture
def node_service(fake_repo) -> NodeService:
    # 같은 fake 인스턴스를 세 자리에 꽂는다 — 세 포트를 한 클래스가 겸하므로
    # 내부 dict 하나를 공유하는 지금 동작이 그대로 유지된다.
    return NodeService(
        node_repository=fake_repo,
        aircon_repository=fake_repo,
        hub_repository=fake_repo,
    )


@pytest.fixture
def hub_service(fake_repo, fake_store_repo) -> HubService:
    return HubService(
        hub_repository=fake_repo,
        node_repository=fake_repo,
        device_queries=fake_repo,
        store_repository=fake_store_repo,
    )


@pytest.fixture
def device_registration_service(fake_repo) -> DeviceRegistrationService:
    return DeviceRegistrationService(hub_repository=fake_repo, node_repository=fake_repo)


@pytest.fixture
def node_config_service() -> NodeConfigService:
    return NodeConfigService()


# ---------------------------------------------------------------------------
# FakeCommandService
# ---------------------------------------------------------------------------


class FakeCommandService:
    """진짜 CommandService의 계약을 반영한다 — send_command가 허브 식별자를 MAC으로 해석한다.

    해석을 흉내내지 않으면 가짜가 진짜 계약과 갈라져 테스트가 거짓 안심을 준다:
    유스케이스가 UUID를 넘겨도 가짜는 그대로 기록하므로 "MAC 토픽으로 나가는가"를
    검증할 수 없다. 해석 책임은 CommandService가 소유하므로(eaadda5) 가짜도 같이 진다.
    """

    def __init__(self, hub_service=None):
        self.hub_service = hub_service
        self.sent_commands: list[CommandEnvelope] = []
        self._next_cmd_id = 1

    async def send_command(self, hub_id: str, commands: list[Command]) -> int:
        # 진짜와 동일하게 진입점에서 한 번 해석 — 이미 MAC이면 no-op.
        hub_mac = self.hub_service.resolve_mac(hub_id) if self.hub_service else hub_id
        cmd_id = self._next_cmd_id
        self._next_cmd_id += 1
        for cmd in commands:
            cmd.cmd_id = cmd_id
        self.sent_commands.append(CommandEnvelope(hub_id=hub_mac, commands=commands))
        return cmd_id


# ---------------------------------------------------------------------------
# Fixtures — new usecases
# ---------------------------------------------------------------------------


@pytest.fixture
def fake_command_service(hub_service):
    return FakeCommandService(hub_service=hub_service)


@pytest.fixture
def delete_aircon_usecase(node_service, aircon_service):
    from app.core.application.device import DeleteAirconUsecase

    return DeleteAirconUsecase(node_service, aircon_service)


@pytest.fixture
def pair_nodes_with_aircon_usecase(node_service):
    from app.core.application.device import PairNodesWithAirconUsecase

    return PairNodesWithAirconUsecase(node_service)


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
def register_hub_usecase(hub_service):
    from app.core.application.device import RegisterHubUsecase

    return RegisterHubUsecase(hub_service)


@pytest.fixture
def get_hub_detail_usecase(hub_service):
    from app.core.application.device import GetHubDetailUsecase

    return GetHubDetailUsecase(hub_service)


@pytest.fixture
def unregister_hub_usecase(hub_service):
    from app.core.application.device import UnregisterHubUsecase

    return UnregisterHubUsecase(hub_service)


@pytest.fixture
def list_unassigned_nodes_usecase(node_service):
    from app.core.application.device import ListUnassignedNodesUsecase

    return ListUnassignedNodesUsecase(node_service)


@pytest.fixture
def list_unregistered_hubs_usecase(hub_service):
    from app.core.application.device import ListUnregisteredHubsUsecase

    return ListUnregisteredHubsUsecase(hub_service)


@pytest.fixture
def set_protocol_usecase(node_config_service, fake_command_service):
    from app.core.application.device import SetProtocolUsecase

    return SetProtocolUsecase(node_config_service, fake_command_service)


@pytest.fixture
def set_interval_usecase(node_config_service, fake_command_service):
    from app.core.application.device import SetIntervalUsecase

    return SetIntervalUsecase(node_config_service, fake_command_service)


@pytest.fixture
def reset_node_usecase(node_config_service, fake_command_service):
    from app.core.application.device import ResetNodeUsecase

    return ResetNodeUsecase(node_config_service, fake_command_service)


@pytest.fixture
def reset_hub_usecase(node_config_service, fake_command_service, hub_service):
    from app.core.application.device import ResetHubUsecase

    return ResetHubUsecase(node_config_service, fake_command_service, hub_service)


@pytest.fixture
def hub_status_usecase(fake_command_service):
    from app.core.application.device import HubStatusUsecase

    return HubStatusUsecase(fake_command_service)


@pytest.fixture
def test_usecase(fake_command_service):
    from app.core.application.device import TestUsecase

    return TestUsecase(fake_command_service)
