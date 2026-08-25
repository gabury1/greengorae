"""유스케이스가 **진짜 도메인 서비스**와 조합될 때의 흐름 4건.

NOTE **서비스를 대역으로 갈아끼우지 않는 유일한 유닛 층이다.** 다른 유닛은 전부 서비스를
fake 로 바꾸므로, 이 파일이 사라지면 **유스케이스↔서비스 조립이 실제로 맞는지 재는 자리가
`tests/unit/` 어디에도 없다**(2026-08-07 감사).

`FakeDeviceRepository` 만 대역이고 서비스는 실물을 세운다.

NOTE 표제가 한동안 거짓이었다 — "미구현 상태에서 실패해야 함"은 착수 시점 문구다.
"""

import pytest
from datetime import datetime, timezone
from uuid import uuid4

from app.core.domain.services.device.aircon_service import AirconService
from app.core.domain.services.device.node_service import NodeService
from app.core.domain.services.device.pairing_service import PairingService
from tests.conftest import (
    make_aircon,
    make_hub,
    make_node,
    FakeDeviceRepository,
    FakeHubRepository,
    FakeNodeRepository,
    FakeStoreQueries,
)


@pytest.fixture
def repo() -> FakeDeviceRepository:
    return FakeDeviceRepository()


@pytest.fixture
def store_repo() -> FakeStoreQueries:
    return FakeStoreQueries()


@pytest.fixture
def services(repo, store_repo):
    return (
        AirconService(aircon_repository=repo, device_queries=repo, store_queries=store_repo),
        NodeService(
            node_repository=FakeNodeRepository(repo),
            aircon_repository=repo,
            hub_repository=FakeHubRepository(repo),
            pairing_service=PairingService(),
        ),
        repo,
        store_repo,
    )


class TestDeleteAirconOrchestration:
    """조율이 아니라 원자 한 번 — 노드 해제와 에어컨 삭제가 한 호출 안에서 끝난다.

    전에는 이 클래스가 `node_svc.unpair_all()` → `aircon_svc.delete()` 두 호출의
    **순서**를 재고 있었다. 그 순서가 곧 두 트랜잭션이었고 그 사이가 FK 사고 창이라
    호출 자체가 하나로 합쳐졌다 — 어서션(해제 수·에어컨 소멸·노드 잔존)은 그대로다.
    """

    def test_delete_aircon_unpairs_then_deletes(self, services):
        """에어컨 삭제 시 물린 노드가 함께 해제되고 그 수가 반환된다."""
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

        # Execute: 원자 한 번(해제 + 삭제)
        count = aircon_svc.decommission(store_id, aircon.id)

        # Assert
        assert count == 2
        assert aircon.id not in repo.aircons
        assert repo.nodes[node1.id].aircon_id is None
        assert repo.nodes[node2.id].aircon_id is None
        # 노드 자체는 삭제되지 않음
        assert node1.id in repo.nodes
        assert node2.id in repo.nodes

    def test_delete_aircon_no_nodes(self, services):
        """노드 없는 에어컨도 정상 삭제, 해제 수는 0 반환."""
        aircon_svc, node_svc, repo, store_repo = services

        store_id = uuid4()
        store_repo.stores.add(store_id)
        aircon = make_aircon(store_id)
        repo.aircons[aircon.id] = aircon

        count = aircon_svc.decommission(store_id, aircon.id)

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
        node_svc.pair(sensor_node.id, aircon.id, now=datetime.now(timezone.utc))

        node_svc.validate_for_pairing(ir_node.id, aircon.id, "IR_NODE")
        node_svc.pair(ir_node.id, aircon.id, now=datetime.now(timezone.utc))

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

        # Execute: validate → pair. 슬롯 비우기(구 `unpair_slot`)는 별도 호출이 아니라
        # 원자 `claim_slot` 안에서 같은 트랜잭션으로 일어난다 — 어서션은 그대로다.
        node_svc.validate_for_pairing(new_sensor.id, aircon.id, "SENSOR_NODE")
        node_svc.pair(new_sensor.id, aircon.id, now=datetime.now(timezone.utc))

        # Assert
        assert repo.nodes[old_sensor.id].aircon_id is None
        assert repo.nodes[new_sensor.id].aircon_id == aircon.id
