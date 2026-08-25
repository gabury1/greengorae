from datetime import datetime, timezone

import pytest
from uuid import uuid4

from app.common.error import AppException, DeviceErrorCode, StoreErrorCode
from app.core.domain.services.device.hub_service import HubService
from tests.conftest import make_hub, make_node, make_aircon

# 시각은 usecase 가 읽어 내려보낸다(AssignHubUsecase 의 clock) — 서비스는 받기만 한다.
NOW = datetime(2026, 7, 31, 12, 0, tzinfo=timezone.utc)


class TestHubService:
    def test_assign_hub_success(self, hub_service: HubService, fake_repo, fake_store_queries):
        """미할당 허브를 매장에 할당하면 store_id가 설정된다."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=None, mac_address="AA:BB:CC:DD:EE:00")
        fake_repo.hubs[hub.id] = hub
        fake_repo._hub_mac_index[hub.mac_address] = hub.id

        result = hub_service.assign("AA:BB:CC:DD:EE:00", store_id, "매장 허브 1", now=NOW)

        assert result.store_id == store_id
        assert result.name == "매장 허브 1"
        assert fake_repo.hubs[hub.id].store_id == store_id

    def test_assign_hub_not_in_unassigned_pool(self, hub_service: HubService, fake_repo, fake_store_queries):
        """MAC 주소가 미할당 목록에 없으면 HUB_NOT_UNREGISTERED 에러."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)

        with pytest.raises(AppException) as exc_info:
            hub_service.assign("FF:FF:FF:FF:FF:FF", store_id, "없는 허브", now=NOW)

        assert exc_info.value.error_code == DeviceErrorCode.HUB_NOT_UNREGISTERED

    def test_assign_hub_already_assigned(self, hub_service: HubService, fake_repo, fake_store_queries):
        """이미 다른 매장에 할당된 허브를 할당하면 HUB_ALREADY_REGISTERED 에러 (409)."""
        store_id = uuid4()
        other_store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        fake_store_queries.stores.add(other_store_id)
        hub = make_hub(store_id=other_store_id, mac_address="AA:BB:CC:DD:EE:00")
        fake_repo.hubs[hub.id] = hub
        fake_repo._hub_mac_index[hub.mac_address] = hub.id

        with pytest.raises(AppException) as exc_info:
            hub_service.assign("AA:BB:CC:DD:EE:00", store_id, "허브 재등록 시도", now=NOW)

        assert exc_info.value.error_code == DeviceErrorCode.HUB_ALREADY_REGISTERED

    def test_assign_hub_store_not_found(self, hub_service: HubService, fake_repo, fake_store_queries):
        """존재하지 않는 매장에 허브를 등록하면 STORE_NOT_FOUND.

        무결성 자체는 DB FK(fk_hubs_store_id_stores)가 지킨다. 앱 레벨 선검증의 목적은
        IntegrityError(500) 대신 도메인 에러(404)를 주는 것이다. 에어컨 등록
        (aircon_service.create)엔 있던 store_exists 검증이 허브 등록 경로엔 누락돼,
        존재하지 않는 매장으로 허브를 등록하면 500이 나던 것을 404로 고쳤다.
        """
        store_id = uuid4()  # fake_store_queries.stores에 넣지 않음 = 존재하지 않는 매장
        hub = make_hub(store_id=None, mac_address="AA:BB:CC:DD:EE:00")
        fake_repo.hubs[hub.id] = hub
        fake_repo._hub_mac_index[hub.mac_address] = hub.id

        with pytest.raises(AppException) as exc_info:
            hub_service.assign("AA:BB:CC:DD:EE:00", store_id, "고아 허브", now=NOW)

        assert exc_info.value.error_code == StoreErrorCode.STORE_NOT_FOUND
        # 검증 실패 시 store_id가 박히지 않아야(고아 미생성)
        assert fake_repo.hubs[hub.id].store_id is None

    def test_unassign_hub_success_with_node_unpair(
        self,
        hub_service: HubService,
        fake_repo,
        fake_store_queries,
    ):
        """허브 해제 시 소속 노드의 에어컨 페어링도 모두 해제되고, 푼 노드 수를 돌려준다.

        MAC 도 함께 돌아온다 — 부르는 쪽(감사)이 해제 뒤에는 이 매장 술어로 못 찾는 값이라,
        서비스가 경계를 판정하며 읽은 것을 그대로 실어 보낸다.
        """
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=store_id, mac_address="AA:BB:CC:DD:EE:00")
        fake_repo.hubs[hub.id] = hub
        fake_repo._hub_mac_index[hub.mac_address] = hub.id

        aircon1 = make_aircon(store_id=store_id)
        aircon2 = make_aircon(store_id=store_id, name="주방 에어컨")
        fake_repo.aircons[aircon1.id] = aircon1
        fake_repo.aircons[aircon2.id] = aircon2

        node1 = make_node(
            hub_id=hub.id,
            aircon_id=aircon1.id,
            mac_address="11:11:11:11:11:11",
            node_type="SENSOR_NODE",
        )
        node2 = make_node(
            hub_id=hub.id,
            aircon_id=aircon2.id,
            mac_address="22:22:22:22:22:22",
            node_type="IR_NODE",
        )
        fake_repo.nodes[node1.id] = node1
        fake_repo.nodes[node2.id] = node2

        result = hub_service.unassign(hub.id, store_id, now=NOW)

        assert fake_repo.hubs[hub.id].store_id is None
        assert fake_repo.nodes[node1.id].aircon_id is None
        assert fake_repo.nodes[node2.id].aircon_id is None
        assert result.unpaired_nodes == 2
        assert result.hub_mac == hub.mac_address, "해제 뒤에는 못 읽는 값이라 여기서 실어 보내야 한다"

    def test_unassign_wraps_both_writes_in_one_transaction(
        self,
        hub_service: HubService,
        fake_repo,
        fake_store_queries,
        fake_unit_of_work,
    ):
        """소속 해제와 자식 해제가 **한 경계 안**이다 — 갈리면 dangling 행이 남는다.

        한때 그 묶음은 원자 `HubRepository.release` 였고 트랜잭션 경계가 어댑터에만
        있었다. 지금은 조율이 여기 있으므로 "블록을 열었나"가 곧 그 계약이다.
        경계가 실제로 롤백까지 지는지는 실 DB 짝이 잰다
        (`tests/integration/…::test_unassign_rolls_back_the_hub_when_unpairing_fails`).
        """
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=store_id, mac_address="AA:BB:CC:DD:EE:00")
        fake_repo.hubs[hub.id] = hub
        fake_repo._hub_mac_index[hub.mac_address] = hub.id

        hub_service.unassign(hub.id, store_id, now=NOW)

        assert fake_unit_of_work.entered == 1, "해제가 트랜잭션 경계를 안 열었다"

    def test_unassign_of_another_store_opens_no_transaction(
        self,
        hub_service: HubService,
        fake_repo,
        fake_store_queries,
        fake_unit_of_work,
    ):
        """경계 판정이 블록 **앞**이다 — 남의 매장이면 아무 쓰기도 시작하지 않는다."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=store_id, mac_address="AA:BB:CC:DD:EE:00")
        fake_repo.hubs[hub.id] = hub

        with pytest.raises(AppException) as exc_info:
            hub_service.unassign(hub.id, uuid4(), now=NOW)

        assert exc_info.value.error_code == DeviceErrorCode.HUB_NOT_FOUND
        assert fake_unit_of_work.entered == 0
        assert fake_repo.hubs[hub.id].store_id == store_id

    def test_unassign_hub_not_found(self, hub_service: HubService, fake_repo, fake_store_queries):
        """존재하지 않는 hub_id로 해제하면 HUB_NOT_FOUND 에러."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)

        with pytest.raises(AppException) as exc_info:
            hub_service.unassign(uuid4(), store_id, now=NOW)

        assert exc_info.value.error_code == DeviceErrorCode.HUB_NOT_FOUND

    def test_unassign_hub_no_nodes(self, hub_service: HubService, fake_repo, fake_store_queries):
        """소속 노드가 없는 허브를 해제하면 store_id가 None이 되고 푼 노드 수는 0이다."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=store_id, mac_address="AA:BB:CC:DD:EE:00")
        fake_repo.hubs[hub.id] = hub
        fake_repo._hub_mac_index[hub.mac_address] = hub.id

        result = hub_service.unassign(hub.id, store_id, now=NOW)

        assert fake_repo.hubs[hub.id].store_id is None
        assert result.unpaired_nodes == 0
