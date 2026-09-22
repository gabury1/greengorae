"""NodeService 의 페어링 자격 판정 9건 — 존재 · 미배정 · 타입 일치 · 같은 매장.

사라지면 이미 물린 노드를 다시 물리거나 타 매장 노드를 붙여도 통과한다.

NOTE 표제가 한동안 거짓이었다 — "미구현 상태에서 실패해야 함"은 착수 시점 문구이고,
      `domain/services/device/node_service.py` 는 구현돼 있다(2026-08-07 감사).
"""

import pytest
from datetime import datetime, timezone
from uuid import uuid4

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.services.device.node_service import NodeService
from app.core.domain.services.device.pairing_service import PairingService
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

    def test_validate_an_unassigned_node_is_not_in_store(self, node_service, fake_repo, fake_store_queries):
        """무소속 노드(hub_id IS NULL)는 허브 조회 없이 바로 NODE_NOT_IN_STORE.

        `find(hub_id=None)` 이 우연히 0행을 돌려주는 것에 기대지 않는다는 것을 잰다 —
        조회 자체를 안 하고 미리 거른다.
        """
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon
        node = make_node(None, node_type="SENSOR_NODE", mac_address="11:22:33:44:55:09")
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


# `validate_for_pairing` 이 밟는 조회↔판정의 대본. **순서가 계약이다** — 이 목록이
# 그 메서드 주석("노드 존재/타입 확인 뒤라야 hub 조회가 안전하다")의 기계 판독 가능한
# 사본이다:
#   0 노드 조회
#   1 존재·타입 판정 — 여기서 걸러야 아래 `node.hub_id` 가 성립한다
#   2 에어컨 조회(전역) — 매장을 여기서 알아낸다
#   3 그 매장으로 허브 조회 — 경계를 친다
#   4 배치 판정 — 조회 결과 셋을 함께 본다
_VALIDATE_FOR_PAIRING_SCRIPT = [
    "node_repository.find",
    "check_node",
    "aircon_repository.find",
    "hub_repository.find",
    "check_placement",
]


class _RecordingRepository:
    """저장소 호출을 공유 목록에 적고 그대로 흘려보낸다 — 조회 자체는 진짜 fake 가 한다."""

    def __init__(self, inner, name: str, trail: list[str]):
        self._inner = inner
        self._name = name
        self._trail = trail

    def __getattr__(self, slot: str):
        attr = getattr(self._inner, slot)

        def _call(*args, **kwargs):
            self._trail.append(f"{self._name}.{slot}")
            return attr(*args, **kwargs)

        return _call


class _RecordingPairingService(PairingService):
    """판정 호출을 **저장소와 같은 목록**에 적는다 — 한 줄이라야 인터리브가 보인다."""

    def __init__(self, trail: list[str]):
        self._trail = trail

    def check_node(self, node, expected_type: str) -> None:
        self._trail.append("check_node")
        super().check_node(node, expected_type)

    def check_placement(self, node, aircon, hub, aircon_id) -> None:
        self._trail.append("check_placement")
        super().check_placement(node, aircon, hub, aircon_id)


def _recording_node_service(fake_node_repo, fake_repo, fake_hub_repo) -> tuple[NodeService, list[str]]:
    trail: list[str] = []
    service = NodeService(
        node_repository=_RecordingRepository(fake_node_repo, "node_repository", trail),
        aircon_repository=_RecordingRepository(fake_repo, "aircon_repository", trail),
        hub_repository=_RecordingRepository(fake_hub_repo, "hub_repository", trail),
        pairing_service=_RecordingPairingService(trail),
    )
    return service, trail


class TestValidateForPairingInterleavesLookupsAndChecks:
    """조회와 판정이 **번갈아** 일어나는 순서가 계약이다.

    `NodeService` 가 `PairingService` 를 생성자로 받으면서 판정이 모듈 함수 호출에서
    협력자 호출로 바뀌었다. 그 참에 조회를 앞으로 몰면(먼저 다 읽고 나중에 다 판정)
    **없는 노드에서 `node.hub_id` 가 AttributeError 로 터진다** — 요청자는
    NODE_NOT_FOUND 대신 500 을 받고, 에러코드로 원인을 가르던 계약이 사라진다.
    아래 두 단언이 그 자리를 못박는다.
    """

    def test_the_trail_alternates_lookup_and_judgement(
        self, fake_repo, fake_hub_repo, fake_node_repo, fake_store_queries
    ):
        """통과하는 요청이 대본 그대로 다섯 걸음을 밟는다."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon
        node = make_node(hub.id, node_type="SENSOR_NODE", mac_address="11:22:33:44:55:01")
        fake_repo.nodes[node.id] = node
        service, trail = _recording_node_service(fake_node_repo, fake_repo, fake_hub_repo)

        service.validate_for_pairing(node.id, aircon.id, "SENSOR_NODE")

        assert trail == _VALIDATE_FOR_PAIRING_SCRIPT

    def test_a_missing_node_is_judged_before_the_next_lookup(
        self, fake_repo, fake_hub_repo, fake_node_repo, fake_store_queries
    ):
        """없는 노드는 **다음 조회 전에** 걸린다 — 조회를 앞으로 몰면 여기서 500 이 된다."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon
        service, trail = _recording_node_service(fake_node_repo, fake_repo, fake_hub_repo)

        with pytest.raises(AppException) as exc_info:
            service.validate_for_pairing(uuid4(), aircon.id, "SENSOR_NODE")

        assert exc_info.value.error_code == DeviceErrorCode.NODE_NOT_FOUND
        assert trail == ["node_repository.find", "check_node"], (
            "노드 판정 뒤에도 조회가 더 있었다 — 그 자리가 AttributeError 로 터지는 경로다"
        )


class TestPairRejudgesAtWriteTime:
    """위 검증은 **락 없는 별도 트랜잭션**이다 — 판정이 쓰기 시점에도 있어야 한다.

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
