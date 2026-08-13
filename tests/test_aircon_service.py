"""AirconService 의 생성·검증 규칙 11건 — 매장 존재 · 허브 소속 · 모델/프로토콜.

사라지면 에어컨을 남의 매장 허브에 붙이거나 지원 안 하는 프로토콜로 만들어도 통과한다.

NOTE 표제가 한동안 거짓이었다 — "미구현 상태에서 실패해야 함"은 착수 시점 문구이고,
      `domain/services/device/aircon_service.py` 는 구현돼 있다(2026-08-07 감사).
"""

import pytest
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from app.common.error import AppException, DeviceErrorCode, StoreErrorCode
from tests.conftest import make_aircon, make_hub, make_node

NOW = datetime(2026, 7, 31, 12, 0, tzinfo=timezone.utc)


class TestAirconServiceCreate:
    def test_create_aircon_success(self, aircon_service, fake_repo, fake_store_queries):
        """매장이 존재하면 에어컨이 정상 생성되어야 한다."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub

        result = aircon_service.create(
            store_id,
            "홀 에어컨",
            "WINIA",
            "TCL112AC",
            Decimal("2.5"),
            now=NOW,
        )

        assert result.store_id == store_id
        assert result.name == "홀 에어컨"
        assert result.brand == "WINIA"
        assert result.protocol == "TCL112AC"
        assert result.rated_kw == Decimal("2.5")
        assert result.status == "ACTIVE"

    def test_create_aircon_store_not_found(self, aircon_service, fake_repo):
        """존재하지 않는 매장에 에어컨 생성 시 STORE_NOT_FOUND 예외."""
        with pytest.raises(AppException) as exc_info:
            aircon_service.create(uuid4(), "홀 에어컨", "WINIA", "TCL112AC", Decimal("2.5"), now=NOW)
        assert exc_info.value.error_code == StoreErrorCode.STORE_NOT_FOUND


class TestAirconServiceDecommission:
    def test_decommission_aircon_success(self, aircon_service, fake_repo, fake_store_queries):
        """존재하는 에어컨 폐기 시 repo에서 제거되어야 한다."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon

        unpaired = aircon_service.decommission(store_id, aircon.id)

        assert aircon.id not in fake_repo.aircons
        assert unpaired == 0

    def test_decommission_aircon_not_found(self, aircon_service, fake_repo, fake_store_queries):
        """존재하지 않는 에어컨 폐기 시 AIRCON_NOT_FOUND 예외."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)

        with pytest.raises(AppException) as exc_info:
            aircon_service.decommission(store_id, uuid4())
        assert exc_info.value.error_code == DeviceErrorCode.AIRCON_NOT_FOUND

    def test_decommission_unpairs_every_node_and_returns_the_count(
        self, aircon_service, fake_repo, fake_store_queries
    ):
        """구 `NodeService.unpair_all` 이 재던 것 — 물린 노드 2개가 풀리고 2가 반환된다.

        해제 자체는 이제 원자 안에서 일어나므로 세는 자리도 여기로 옮겨왔다.
        노드 행 자체는 남는다(해제이지 삭제가 아니다).
        """
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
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

        unpaired = aircon_service.decommission(store_id, aircon.id)

        assert unpaired == 2
        assert fake_repo.nodes[node1.id].aircon_id is None
        assert fake_repo.nodes[node2.id].aircon_id is None
        assert aircon.id not in fake_repo.aircons

    def test_decommission_of_another_store_keeps_the_rows(
        self, aircon_service, fake_repo, fake_store_queries
    ):
        """타 매장 술어로 부르면 404 — **에어컨도 페어링도 안 건드린다.**

        경계 판정이 삭제 문장 앞이 아니라 그 안(잠그는 SELECT)에 있으므로, 거절된
        호출은 노드 해제조차 못 한다. 순서가 뒤집히면 남의 매장 페어링이 먼저 끊긴다.
        """
        owner_store = uuid4()
        other_store = uuid4()
        fake_store_queries.stores.update({owner_store, other_store})
        hub = make_hub(store_id=owner_store)
        fake_repo.hubs[hub.id] = hub
        aircon = make_aircon(owner_store)
        fake_repo.aircons[aircon.id] = aircon
        node = make_node(
            hub.id,
            aircon_id=aircon.id,
            node_type="SENSOR_NODE",
            mac_address="11:22:33:44:55:03",
        )
        fake_repo.nodes[node.id] = node

        with pytest.raises(AppException) as exc_info:
            aircon_service.decommission(other_store, aircon.id)

        assert exc_info.value.error_code == DeviceErrorCode.AIRCON_NOT_FOUND
        assert aircon.id in fake_repo.aircons
        assert fake_repo.nodes[node.id].aircon_id == aircon.id


class TestAirconServiceGetDetail:
    def test_get_detail_with_nodes(self, aircon_service, fake_repo, fake_store_queries):
        """에어컨 + 센서/IR 노드가 있을 때 AirconWithNodesView로 반환."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon

        sensor_node = make_node(
            hub.id,
            aircon_id=aircon.id,
            node_type="SENSOR_NODE",
            mac_address="11:22:33:44:55:01",
        )
        ir_node = make_node(
            hub.id,
            aircon_id=aircon.id,
            node_type="IR_NODE",
            mac_address="11:22:33:44:55:02",
        )
        fake_repo.nodes[sensor_node.id] = sensor_node
        fake_repo.nodes[ir_node.id] = ir_node

        result = aircon_service.get_detail(store_id, aircon.id)

        assert result is not None
        assert result.aircon.id == aircon.id
        assert result.sensor_node is not None
        assert result.sensor_node.id == sensor_node.id
        assert result.ir_node is not None
        assert result.ir_node.id == ir_node.id

    def test_get_detail_not_found(self, aircon_service, fake_repo, fake_store_queries):
        """존재하지 않는 에어컨 조회 시 None 반환."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)

        result = aircon_service.get_detail(store_id, uuid4())

        assert result is None


class TestAirconServiceUpdate:
    def test_update_name_only_preserves_rest(self, aircon_service, fake_repo, fake_store_queries):
        """name만 바꾸면 나머지 필드는 그대로 보존."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        aircon = make_aircon(store_id, name="홀", brand="WINIA")
        aircon.model = "AP-2024"
        aircon.install_location = "홀 남측"
        fake_repo.aircons[aircon.id] = aircon

        result = aircon_service.update(
            store_id,
            aircon.id,
            lambda a: a.change_profile(name="홀 A", now=NOW),
        )

        assert result.name == "홀 A"
        assert result.brand == "WINIA"
        assert result.model == "AP-2024"
        assert result.install_location == "홀 남측"

    def test_update_clear_model_and_location(self, aircon_service, fake_repo, fake_store_queries):
        """explicit None으로 model/install_location을 비울 수 있다."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        aircon = make_aircon(store_id)
        aircon.model = "AP-2024"
        aircon.install_location = "홀 남측"
        fake_repo.aircons[aircon.id] = aircon

        def _clear(a):
            a.change_model(None, now=NOW)
            a.change_install_location(None, now=NOW)

        result = aircon_service.update(store_id, aircon.id, _clear)

        assert result.model is None
        assert result.install_location is None

    def test_update_cross_tenant_not_found(self, aircon_service, fake_repo, fake_store_queries):
        """다른 store_id로 수정 시 AIRCON_NOT_FOUND.

        서비스의 사전 존재확인이 사라졌으므로 판정은 저장소가 진다 — 실 어댑터에서는
        잠그는 SELECT 의 술어(`id AND store_id`)가 0행을 내는 시점이다.
        """
        owner = uuid4()
        other = uuid4()
        fake_store_queries.stores.add(owner)
        fake_store_queries.stores.add(other)
        aircon = make_aircon(owner)
        fake_repo.aircons[aircon.id] = aircon

        with pytest.raises(AppException) as exc_info:
            aircon_service.update(other, aircon.id, lambda a: a.change_profile(name="탈취", now=NOW))
        assert exc_info.value.error_code == DeviceErrorCode.AIRCON_NOT_FOUND
        assert fake_repo.aircons[aircon.id].name != "탈취"
