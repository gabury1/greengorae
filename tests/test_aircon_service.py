"""AirconService 단위 테스트 — 서비스 미구현(NotImplementedError) 상태에서 실패해야 함."""

import pytest
from decimal import Decimal
from uuid import uuid4

from app.common.error import AppException, DeviceErrorCode, StoreErrorCode
from tests.conftest import make_aircon, make_hub, make_node


class TestAirconServiceCreate:
    def test_create_aircon_success(self, aircon_service, fake_repo, fake_store_repo):
        """매장이 존재하면 에어컨이 정상 생성되어야 한다."""
        store_id = uuid4()
        fake_store_repo.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub

        result = aircon_service.create(
            store_id,
            "홀 에어컨",
            "WINIA",
            "TCL112AC",
            Decimal("2.5"),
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
            aircon_service.create(uuid4(), "홀 에어컨", "WINIA", "TCL112AC", Decimal("2.5"))
        assert exc_info.value.error_code == StoreErrorCode.STORE_NOT_FOUND


class TestAirconServiceDelete:
    def test_delete_aircon_success(self, aircon_service, fake_repo, fake_store_repo):
        """존재하는 에어컨 삭제 시 repo에서 제거되어야 한다."""
        store_id = uuid4()
        fake_store_repo.stores.add(store_id)
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon

        aircon_service.delete(store_id, aircon.id)

        assert aircon.id not in fake_repo.aircons

    def test_delete_aircon_not_found(self, aircon_service, fake_repo, fake_store_repo):
        """존재하지 않는 에어컨 삭제 시 AIRCON_NOT_FOUND 예외."""
        store_id = uuid4()
        fake_store_repo.stores.add(store_id)

        with pytest.raises(AppException) as exc_info:
            aircon_service.delete(store_id, uuid4())
        assert exc_info.value.error_code == DeviceErrorCode.AIRCON_NOT_FOUND


class TestAirconServiceGetDetail:
    def test_get_detail_with_nodes(self, aircon_service, fake_repo, fake_store_repo):
        """에어컨 + 센서/IR 노드가 있을 때 AirconWithNodesView로 반환."""
        store_id = uuid4()
        fake_store_repo.stores.add(store_id)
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

    def test_get_detail_not_found(self, aircon_service, fake_repo, fake_store_repo):
        """존재하지 않는 에어컨 조회 시 None 반환."""
        store_id = uuid4()
        fake_store_repo.stores.add(store_id)

        result = aircon_service.get_detail(store_id, uuid4())

        assert result is None


class TestAirconServiceUpdate:
    def test_update_name_only_preserves_rest(self, aircon_service, fake_repo, fake_store_repo):
        """name만 바꾸면 나머지 필드는 그대로 보존."""
        store_id = uuid4()
        fake_store_repo.stores.add(store_id)
        aircon = make_aircon(store_id, name="홀", brand="WINIA")
        aircon.model = "AP-2024"
        aircon.install_location = "홀 남측"
        fake_repo.aircons[aircon.id] = aircon

        result = aircon_service.update(store_id, aircon.id, {"name": "홀 A"})

        assert result.name == "홀 A"
        assert result.brand == "WINIA"
        assert result.model == "AP-2024"
        assert result.install_location == "홀 남측"

    def test_update_clear_model_and_location(self, aircon_service, fake_repo, fake_store_repo):
        """explicit None으로 model/install_location을 비울 수 있다."""
        store_id = uuid4()
        fake_store_repo.stores.add(store_id)
        aircon = make_aircon(store_id)
        aircon.model = "AP-2024"
        aircon.install_location = "홀 남측"
        fake_repo.aircons[aircon.id] = aircon

        result = aircon_service.update(
            store_id,
            aircon.id,
            {"model": None, "install_location": None},
        )

        assert result.model is None
        assert result.install_location is None

    def test_update_cross_tenant_not_found(self, aircon_service, fake_repo, fake_store_repo):
        """다른 store_id로 수정 시 AIRCON_NOT_FOUND."""
        owner = uuid4()
        other = uuid4()
        fake_store_repo.stores.add(owner)
        fake_store_repo.stores.add(other)
        aircon = make_aircon(owner)
        fake_repo.aircons[aircon.id] = aircon

        with pytest.raises(AppException) as exc_info:
            aircon_service.update(other, aircon.id, {"name": "탈취"})
        assert exc_info.value.error_code == DeviceErrorCode.AIRCON_NOT_FOUND
