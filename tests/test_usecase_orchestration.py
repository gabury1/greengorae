"""유스케이스 오케스트레이션 통합 테스트 — 서비스 미구현 상태에서 실패해야 함.

서비스들을 조합하여 실제 usecase 흐름을 검증한다.
FakeDeviceRepository를 공유하는 real service 인스턴스를 사용한다.
"""

import pytest
from uuid import uuid4

from app.core.domain.services.device.aircon_service import AirconService
from app.core.domain.services.device.node_service import NodeService
from tests.conftest import make_aircon, make_hub, make_node, FakeDeviceRepository, FakeStoreRepository


@pytest.fixture
def repo() -> FakeDeviceRepository:
    return FakeDeviceRepository()


@pytest.fixture
def store_repo() -> FakeStoreRepository:
    return FakeStoreRepository()


@pytest.fixture
def services(repo, store_repo):
    return (
        AirconService(aircon_repository=repo, device_queries=repo, store_repository=store_repo),
        NodeService(node_repository=repo, aircon_repository=repo, hub_repository=repo),
        repo,
        store_repo,
    )


class TestDeleteAirconOrchestration:
    def test_delete_aircon_unpairs_then_deletes(self, services):
        """에어컨 삭제 시 노드 unpair → 에어컨 삭제 순서로 동작."""
        aircon_svc, node_svc, repo, store_repo = services

        store_id = uuid4()
        store_repo.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        repo.hubs[hub.id] = hub
        aircon = make_aircon(store_id)
        repo.aircons[aircon.id] = aircon

        node1 = make_node(
            hub.id,
            aircon_id=aircon.id,
            node_type="SENSOR_NODE",
            mac_address="11:22:33:44:55:01",
        )
        node2 = make_node(
            hub.id,
            aircon_id=aircon.id,
            node_type="IR_NODE",
            mac_address="11:22:33:44:55:02",
        )
        repo.nodes[node1.id] = node1
        repo.nodes[node2.id] = node2

        # Execute: unpair all → delete aircon
        count = node_svc.unpair_all(aircon.id)
        aircon_svc.delete(store_id, aircon.id)

        # Assert
        assert count == 2
        assert aircon.id not in repo.aircons
        assert repo.nodes[node1.id].aircon_id is None
        assert repo.nodes[node2.id].aircon_id is None
        # 노드 자체는 삭제되지 않음
        assert node1.id in repo.nodes
        assert node2.id in repo.nodes

    def test_delete_aircon_no_nodes(self, services):
        """노드 없는 에어컨도 정상 삭제, unpair_all은 0 반환."""
        aircon_svc, node_svc, repo, store_repo = services

        store_id = uuid4()
        store_repo.stores.add(store_id)
        aircon = make_aircon(store_id)
        repo.aircons[aircon.id] = aircon

        count = node_svc.unpair_all(aircon.id)
        aircon_svc.delete(store_id, aircon.id)

        assert count == 0
        assert aircon.id not in repo.aircons


class TestPairNodesOrchestration:
    def test_pair_nodes_validate_then_pair(self, services):
        """검증 후 페어링: 센서 + IR 노드 모두 에어컨에 배정."""
        aircon_svc, node_svc, repo, store_repo = services

        store_id = uuid4()
        store_repo.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        repo.hubs[hub.id] = hub
        aircon = make_aircon(store_id)
        repo.aircons[aircon.id] = aircon

        sensor_node = make_node(
            hub.id,
            node_type="SENSOR_NODE",
            mac_address="11:22:33:44:55:01",
        )
        ir_node = make_node(hub.id, node_type="IR_NODE", mac_address="11:22:33:44:55:02")
        repo.nodes[sensor_node.id] = sensor_node
        repo.nodes[ir_node.id] = ir_node

        # Execute: validate then pair each
        node_svc.validate_for_pairing(sensor_node.id, aircon.id, "SENSOR_NODE")
        node_svc.pair(sensor_node.id, aircon.id)

        node_svc.validate_for_pairing(ir_node.id, aircon.id, "IR_NODE")
        node_svc.pair(ir_node.id, aircon.id)

        # Assert
        assert repo.nodes[sensor_node.id].aircon_id == aircon.id
        assert repo.nodes[ir_node.id].aircon_id == aircon.id

    def test_pair_replaces_existing_slot(self, services):
        """기존 슬롯의 노드를 교체: 기존 노드 unpair → 새 노드 validate → pair."""
        aircon_svc, node_svc, repo, store_repo = services

        store_id = uuid4()
        store_repo.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        repo.hubs[hub.id] = hub
        aircon = make_aircon(store_id)
        repo.aircons[aircon.id] = aircon

        # 기존 센서 노드 (이미 페어링됨)
        old_sensor = make_node(
            hub.id,
            aircon_id=aircon.id,
            node_type="SENSOR_NODE",
            mac_address="11:22:33:44:55:01",
        )
        repo.nodes[old_sensor.id] = old_sensor

        # 새 센서 노드 (미배정)
        new_sensor = make_node(
            hub.id,
            node_type="SENSOR_NODE",
            mac_address="11:22:33:44:55:03",
        )
        repo.nodes[new_sensor.id] = new_sensor

        # Execute: unpair_slot → validate → pair
        node_svc.unpair_slot(aircon.id, "SENSOR_NODE")
        node_svc.validate_for_pairing(new_sensor.id, aircon.id, "SENSOR_NODE")
        node_svc.pair(new_sensor.id, aircon.id)

        # Assert
        assert repo.nodes[old_sensor.id].aircon_id is None
        assert repo.nodes[new_sensor.id].aircon_id == aircon.id
