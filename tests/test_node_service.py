"""NodeService 의 페어링 자격 판정 9건 — 존재 · 미배정 · 타입 일치 · 같은 매장.

사라지면 이미 물린 노드를 다시 물리거나 타 매장 노드를 붙여도 통과한다.

NOTE 표제가 한동안 거짓이었다 — "미구현 상태에서 실패해야 함"은 착수 시점 문구이고,
      `domain/services/device/node_service.py` 는 구현돼 있다(2026-08-07 감사).
"""

import pytest
from datetime import datetime, timezone
from uuid import uuid4

from app.common.error import AppException, DeviceErrorCode
from tests.conftest import make_aircon, make_hub, make_node


class TestNodeServiceValidateForPairing:
    def test_validate_for_pairing_success(self, node_service, fake_repo, fake_store_queries):
        """노드가 존재하고, 미배정이며, 타입 일치, 같은 매장 소속이면 Node 반환."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon
        node = make_node(hub.id, node_type="SENSOR_NODE", mac_address="11:22:33:44:55:01")
        fake_repo.nodes[node.id] = node

        result = node_service.validate_for_pairing(node.id, aircon.id, "SENSOR_NODE")

        assert result.id == node.id
        assert result.node_type == "SENSOR_NODE"

    def test_validate_node_not_found(self, node_service, fake_repo, fake_store_queries):
        """존재하지 않는 node_id → NODE_NOT_FOUND."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon

        with pytest.raises(AppException) as exc_info:
            node_service.validate_for_pairing(uuid4(), aircon.id, "SENSOR_NODE")
        assert exc_info.value.error_code == DeviceErrorCode.NODE_NOT_FOUND

    def test_validate_node_not_in_store(self, node_service, fake_repo, fake_store_queries):
        """노드의 허브가 다른 매장 소속이면 NODE_NOT_IN_STORE."""
        store_a = uuid4()
        store_b = uuid4()
        fake_store_queries.stores.add(store_a)
        fake_store_queries.stores.add(store_b)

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
        assert exc_info.value.error_code == DeviceErrorCode.NODE_NOT_IN_STORE

    def test_validate_node_type_mismatch(self, node_service, fake_repo, fake_store_queries):
        """노드가 SENSOR_NODE인데 expected_type이 IR_NODE이면 NODE_TYPE_MISMATCH."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon
        node = make_node(hub.id, node_type="SENSOR_NODE", mac_address="11:22:33:44:55:01")
        fake_repo.nodes[node.id] = node

        with pytest.raises(AppException) as exc_info:
            node_service.validate_for_pairing(node.id, aircon.id, "IR_NODE")
        assert exc_info.value.error_code == DeviceErrorCode.NODE_TYPE_MISMATCH

    def test_validate_node_already_paired(self, node_service, fake_repo, fake_store_queries):
        """이미 다른 에어컨에 배정된 노드 → NODE_ALREADY_PAIRED (409)."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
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
        assert exc_info.value.error_code == DeviceErrorCode.NODE_ALREADY_PAIRED


class TestPairRejudgesAtWriteTime:
    """⭐ 위 검증은 **락 없는 별도 트랜잭션**이다 — 판정이 쓰기 시점에도 있어야 한다.

    `validate_for_pairing` 과 `pair` 사이에 다른 요청이 그 노드를 물면, 검증은 이미
    통과한 뒤라 아무 말도 안 한다. 그 창을 닫는 것은 저장소가 대상 행을 잡고
    `Node.pair_with` 에 다시 묻는 것이다(2026-08-02). 여기서는 검증을 건너뛰고 `pair`
    만 불러 **쓰기 경로 자신이 판정하는지**를 잰다 — 대역이 인자만 담으면 빨개진다.
    """

    def test_pairing_a_node_owned_by_another_aircon_is_refused(
        self, node_service, fake_repo, fake_store_queries
    ):
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        aircon_a = make_aircon(store_id)
        aircon_b = make_aircon(store_id, name="주방 에어컨")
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
            node_service.pair(node.id, aircon_b.id, now=datetime.now(timezone.utc))

        assert exc_info.value.error_code == DeviceErrorCode.NODE_ALREADY_PAIRED
        assert fake_repo.nodes[node.id].aircon_id == aircon_a.id, "거절인데 매핑이 바뀌었다"

    def test_repairing_the_same_aircon_stays_idempotent(self, node_service, fake_repo, fake_store_queries):
        """재시도가 500 이 되면 안 된다 — `Node.pair_with` 가 같은 에어컨을 멱등 허용한다."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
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

        node_service.pair(node.id, aircon.id, now=datetime.now(timezone.utc))

        assert fake_repo.nodes[node.id].aircon_id == aircon.id


class TestNodeServiceUnpair:
    def test_unpair_success(self, node_service, fake_repo, fake_store_queries):
        """배정된 노드를 해제하면 aircon_id가 None이 된다."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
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

        node_service.unpair(node.id, aircon.id, now=datetime.now(timezone.utc))

        assert fake_repo.nodes[node.id].aircon_id is None

    def test_unpair_wrong_aircon(self, node_service, fake_repo, fake_store_queries):
        """노드가 aircon_a에 속해있는데 aircon_b로 unpair 시 NODE_NOT_FOUND."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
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
            node_service.unpair(node.id, aircon_b.id, now=datetime.now(timezone.utc))
        assert exc_info.value.error_code == DeviceErrorCode.NODE_NOT_FOUND

    # `unpair_all`(에어컨에 물린 노드 일괄 해제)은 `AirconRepository.delete`(정본 D)
    # 로 흡수됐다. 같은 것을 재는 테스트는
    # tests/test_aircon_service.py::TestAirconServiceDecommission
    # ::test_decommission_unpairs_every_node_and_returns_the_count 에 있다.
