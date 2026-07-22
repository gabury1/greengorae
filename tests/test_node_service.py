"""NodeService 단위 테스트 — 서비스 미구현(NotImplementedError) 상태에서 실패해야 함."""

import pytest
from uuid import uuid4

from app.common.error import AppException, DashboardErrorCode
from tests.conftest import make_aircon, make_hub, make_node


class TestNodeServiceValidateForPairing:
    def test_validate_for_pairing_success(self, node_service, fake_repo, fake_store_repo):
        """노드가 존재하고, 미배정이며, 타입 일치, 같은 매장 소속이면 Node 반환."""
        store_id = uuid4()
        fake_store_repo.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon
        node = make_node(hub.id, node_type="SENSOR_NODE", mac_address="11:22:33:44:55:01")
        fake_repo.nodes[node.id] = node

        result = node_service.validate_for_pairing(node.id, aircon.id, "SENSOR_NODE")

        assert result.id == node.id
        assert result.node_type == "SENSOR_NODE"

    def test_validate_node_not_found(self, node_service, fake_repo, fake_store_repo):
        """존재하지 않는 node_id → NODE_NOT_FOUND."""
        store_id = uuid4()
        fake_store_repo.stores.add(store_id)
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon

        with pytest.raises(AppException) as exc_info:
            node_service.validate_for_pairing(uuid4(), aircon.id, "SENSOR_NODE")
        assert exc_info.value.error_code == DashboardErrorCode.NODE_NOT_FOUND

    def test_validate_node_not_in_store(self, node_service, fake_repo, fake_store_repo):
        """노드의 허브가 다른 매장 소속이면 NODE_NOT_IN_STORE."""
        store_a = uuid4()
        store_b = uuid4()
        fake_store_repo.stores.add(store_a)
        fake_store_repo.stores.add(store_b)

        # 허브는 store_a에 소속
        hub = make_hub(store_id=store_a)
        fake_repo.hubs[hub.id] = hub

        # 에어컨은 store_b에 소속
        aircon = make_aircon(store_b)
        fake_repo.aircons[aircon.id] = aircon

        # 노드는 store_a의 허브에 연결
        node = make_node(hub.id, node_type="SENSOR_NODE", mac_address="11:22:33:44:55:01")
        fake_repo.nodes[node.id] = node

        with pytest.raises(AppException) as exc_info:
            node_service.validate_for_pairing(node.id, aircon.id, "SENSOR_NODE")
        assert exc_info.value.error_code == DashboardErrorCode.NODE_NOT_IN_STORE

    def test_validate_node_type_mismatch(self, node_service, fake_repo, fake_store_repo):
        """노드가 SENSOR_NODE인데 expected_type이 IR_NODE이면 NODE_TYPE_MISMATCH."""
        store_id = uuid4()
        fake_store_repo.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon
        node = make_node(hub.id, node_type="SENSOR_NODE", mac_address="11:22:33:44:55:01")
        fake_repo.nodes[node.id] = node

        with pytest.raises(AppException) as exc_info:
            node_service.validate_for_pairing(node.id, aircon.id, "IR_NODE")
        assert exc_info.value.error_code == DashboardErrorCode.NODE_TYPE_MISMATCH

    def test_validate_node_already_paired(self, node_service, fake_repo, fake_store_repo):
        """이미 다른 에어컨에 배정된 노드 → NODE_ALREADY_PAIRED (409)."""
        store_id = uuid4()
        fake_store_repo.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        aircon_a = make_aircon(store_id)
        aircon_b = make_aircon(store_id)
        fake_repo.aircons[aircon_a.id] = aircon_a
        fake_repo.aircons[aircon_b.id] = aircon_b

        # 노드는 aircon_a에 배정됨
        node = make_node(
            hub.id,
            aircon_id=aircon_a.id,
            node_type="SENSOR_NODE",
            mac_address="11:22:33:44:55:01",
        )
        fake_repo.nodes[node.id] = node

        with pytest.raises(AppException) as exc_info:
            node_service.validate_for_pairing(node.id, aircon_b.id, "SENSOR_NODE")
        assert exc_info.value.error_code == DashboardErrorCode.NODE_ALREADY_PAIRED


class TestNodeServiceUnpair:
    def test_unpair_success(self, node_service, fake_repo, fake_store_repo):
        """배정된 노드를 해제하면 aircon_id가 None이 된다."""
        store_id = uuid4()
        fake_store_repo.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon
        node = make_node(
            hub.id,
            aircon_id=aircon.id,
            node_type="SENSOR_NODE",
            mac_address="11:22:33:44:55:01",
        )
        fake_repo.nodes[node.id] = node

        node_service.unpair(node.id, aircon.id)

        assert fake_repo.nodes[node.id].aircon_id is None

    def test_unpair_wrong_aircon(self, node_service, fake_repo, fake_store_repo):
        """노드가 aircon_a에 속해있는데 aircon_b로 unpair 시 NODE_NOT_FOUND."""
        store_id = uuid4()
        fake_store_repo.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        aircon_a = make_aircon(store_id)
        aircon_b = make_aircon(store_id)
        fake_repo.aircons[aircon_a.id] = aircon_a
        fake_repo.aircons[aircon_b.id] = aircon_b
        node = make_node(
            hub.id,
            aircon_id=aircon_a.id,
            node_type="SENSOR_NODE",
            mac_address="11:22:33:44:55:01",
        )
        fake_repo.nodes[node.id] = node

        with pytest.raises(AppException) as exc_info:
            node_service.unpair(node.id, aircon_b.id)
        assert exc_info.value.error_code == DashboardErrorCode.NODE_NOT_FOUND

    def test_unpair_all_returns_count(self, node_service, fake_repo, fake_store_repo):
        """에어컨에 2개 노드 배정 → unpair_all 시 2 반환, 모두 aircon_id=None."""
        store_id = uuid4()
        fake_store_repo.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon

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
        fake_repo.nodes[node1.id] = node1
        fake_repo.nodes[node2.id] = node2

        count = node_service.unpair_all(aircon.id)

        assert count == 2
        assert fake_repo.nodes[node1.id].aircon_id is None
        assert fake_repo.nodes[node2.id].aircon_id is None
