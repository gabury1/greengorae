"""aircon·node·hub 서비스 테스트 셋이 안 덮는 메서드 9건.

형제 셋(`test_aircon_service` · `test_node_service` · `test_hub_service`)의 빈틈을
메우는 자리다. 사라지면 그 메서드들이 어디서도 안 재진다.

NOTE **파일명이 "나머지"라 무엇을 지키는지 이름으로 안 보인다.** 어느 메서드가 여기에만
      있는지는 파일을 열어야만 안다 — 형제 파일로 나눠 넣는 것이 옳지만 별건이다.
NOTE 표제가 한동안 거짓이었다 — "미구현 상태에서 실패해야 함"은 착수 시점 문구다
      (2026-08-07 감사).
"""

import pytest
from datetime import datetime, timezone
from uuid import uuid4
from decimal import Decimal

from tests.conftest import make_hub, make_node, make_aircon


# ---------------------------------------------------------------------------
# 공통 fixture
# ---------------------------------------------------------------------------


@pytest.fixture
def setup_store(fake_store_queries):
    store_id = uuid4()
    fake_store_queries.stores.add(store_id)
    return store_id


# ---------------------------------------------------------------------------
# AirconService 추가 테스트
# ---------------------------------------------------------------------------


class TestAirconServiceCreateOptional:
    def test_create_aircon_with_optional_fields(
        self,
        aircon_service,
        fake_repo,
        setup_store,
    ):
        """model, install_location 선택 필드가 있을 때 정상 저장되어야 한다."""
        store_id = setup_store

        # protocol 이 "PBV-18GHH"(모델명) 다 — 목록 밖 값인데 생성 경로가 안 막는다.
        # 그게 오늘의 계약이고 그 자체를 재는 곳은 따로 있다
        # (`tests/integration/test_dashboard_aircon_api_db.py`).
        result = aircon_service.create(
            store_id,
            "매장 에어컨",
            "WINIA",
            "PBV-18GHH",
            Decimal("2.5"),
            model="PBV-18GHH",
            install_location="1층 홀",
            now=datetime(2026, 7, 31, 12, 0, tzinfo=timezone.utc),
        )

        assert result.model == "PBV-18GHH"
        assert result.install_location == "1층 홀"


class TestAirconServiceListByStore:
    def test_list_by_store_returns_multiple(self, aircon_service, fake_repo, setup_store):
        """매장에 에어컨 2개가 있으면 2개의 AirconWithNodesView를 반환한다."""
        store_id = setup_store
        aircon1 = make_aircon(store_id, name="1번 에어컨", brand="WINIA")
        aircon2 = make_aircon(store_id, name="2번 에어컨", brand="LG")
        fake_repo.aircons[aircon1.id] = aircon1
        fake_repo.aircons[aircon2.id] = aircon2

        result = aircon_service.list_by_store(store_id)

        assert len(result) == 2

    def test_list_by_store_empty(self, aircon_service, fake_repo, setup_store):
        """매장은 존재하지만 에어컨이 없으면 빈 리스트를 반환한다."""
        store_id = setup_store

        result = aircon_service.list_by_store(store_id)

        assert result == []


# ---------------------------------------------------------------------------
# NodeService 추가 테스트
# ---------------------------------------------------------------------------


class TestNodeServicePair:
    def test_pair_success(self, node_service, fake_repo, setup_store):
        """미배정 노드 + 에어컨이 있을 때 pair() 호출 시 node.aircon_id가 설정된다."""
        store_id = setup_store
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon
        node = make_node(hub.id, aircon_id=None, node_type="SENSOR_NODE")
        fake_repo.nodes[node.id] = node

        node_service.pair(node.id, aircon.id, now=datetime.now(timezone.utc))

        assert fake_repo.nodes[node.id].aircon_id == aircon.id


class TestNodeServiceSlotReplacement:
    """구 `TestNodeServiceUnpairSlot` 이 재던 것 — 슬롯 비우기는 이제 `pair` 안에 있다.

    `unpair_slot`(조회 → 해제)은 원자 `NodeRepository.claim_slot` 으로 흡수됐다. 그 둘이
    갈려 있으면 사이에 낀 요청이 같은 슬롯을 채워 부분 유니크가 걸린다. 재는 것은
    그대로다: **선점자가 있으면 풀리고, 없으면 조용히 no-op** 이다.
    """

    def test_pair_evicts_the_existing_occupant(self, node_service, fake_repo, setup_store):
        """SENSOR_NODE 슬롯에 노드가 있으면 새 노드를 물릴 때 그 노드가 풀린다."""
        store_id = setup_store
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon
        sensor = make_node(hub.id, aircon_id=aircon.id, node_type="SENSOR_NODE")
        fake_repo.nodes[sensor.id] = sensor
        newcomer = make_node(hub.id, aircon_id=None, node_type="SENSOR_NODE", mac_address="AA:BB:CC:DD:EE:09")
        fake_repo.nodes[newcomer.id] = newcomer

        node_service.pair(newcomer.id, aircon.id, now=datetime.now(timezone.utc))

        assert fake_repo.nodes[sensor.id].aircon_id is None
        assert fake_repo.nodes[newcomer.id].aircon_id == aircon.id

    def test_pair_into_an_empty_slot_evicts_nothing(self, node_service, fake_repo, setup_store):
        """SENSOR_NODE 슬롯이 비어 있으면 축출 대상이 없어도 예외 없이 배정된다."""
        store_id = setup_store
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon
        node = make_node(hub.id, aircon_id=None, node_type="SENSOR_NODE")
        fake_repo.nodes[node.id] = node

        node_service.pair(node.id, aircon.id, now=datetime.now(timezone.utc))

        assert fake_repo.nodes[node.id].aircon_id == aircon.id

    def test_pair_is_idempotent_and_does_not_evict_itself(self, node_service, fake_repo, setup_store):
        """같은 에어컨으로의 재페어링은 자기 자신을 풀었다 다시 물지 않는다."""
        store_id = setup_store
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon
        sensor = make_node(hub.id, aircon_id=aircon.id, node_type="SENSOR_NODE")
        fake_repo.nodes[sensor.id] = sensor

        node_service.pair(sensor.id, aircon.id, now=datetime.now(timezone.utc))

        assert fake_repo.nodes[sensor.id].aircon_id == aircon.id


class TestNodeServiceListUnassigned:
    def test_list_unassigned_returns_only_unassigned(
        self,
        node_service,
        fake_repo,
        setup_store,
    ):
        """허브 소속 노드 3개 중 2개 미배정, 1개 배정 시 미배정 2개만 반환된다."""
        store_id = setup_store
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon

        unassigned1 = make_node(
            hub.id,
            aircon_id=None,
            node_type="SENSOR_NODE",
            mac_address="AA:BB:CC:DD:EE:01",
        )
        unassigned2 = make_node(
            hub.id,
            aircon_id=None,
            node_type="IR_NODE",
            mac_address="AA:BB:CC:DD:EE:02",
        )
        paired = make_node(
            hub.id,
            aircon_id=aircon.id,
            node_type="SENSOR_NODE",
            mac_address="AA:BB:CC:DD:EE:03",
        )
        fake_repo.nodes[unassigned1.id] = unassigned1
        fake_repo.nodes[unassigned2.id] = unassigned2
        fake_repo.nodes[paired.id] = paired

        result = node_service.list_unassigned(store_id)

        assert len(result) == 2
        result_ids = {n.id for n in result}
        assert unassigned1.id in result_ids
        assert unassigned2.id in result_ids
        assert paired.id not in result_ids


# ---------------------------------------------------------------------------
# HubService 추가 테스트
# ---------------------------------------------------------------------------


class TestHubServiceGetDetail:
    def test_hub_get_detail_success(self, hub_service, fake_repo, setup_store):
        """허브와 노드 2개가 있을 때 get_detail()이 HubWithNodesView를 반환한다."""
        store_id = setup_store
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        fake_repo._hub_mac_index[hub.mac_address] = hub.id

        node1 = make_node(
            hub.id,
            node_type="SENSOR_NODE",
            mac_address="AA:BB:CC:DD:EE:01",
        )
        node2 = make_node(hub.id, node_type="IR_NODE", mac_address="AA:BB:CC:DD:EE:02")
        fake_repo.nodes[node1.id] = node1
        fake_repo.nodes[node2.id] = node2

        result = hub_service.get_detail(store_id, hub.id)

        assert result is not None
        assert result.hub.id == hub.id
        assert len(result.nodes) == 2
        node_ids = {n.id for n in result.nodes}
        assert node1.id in node_ids
        assert node2.id in node_ids
