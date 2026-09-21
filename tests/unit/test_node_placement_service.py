"""`NodePlacementService` 단위 테스트 — 사람이 만드는 노드-허브 배치·되돌리기.

`DeviceAssignmentService`(기기가 스스로 보고할 때)와는 다른 창구다 — 여기는 관리자가
대시보드에서 누르는 배치(place)·되돌리기(unplace)를 판정한다(허브 화이트리스트 설계 §5.4).
"""

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.services.device.hub_whitelist_service import HubWhitelistService
from app.core.domain.services.device.node_placement_service import NodePlacementService
from app.core.domain.services.device.registry_gate import RegistryGate
from tests.conftest import (
    FakeDeviceLedgerRepository,
    FakeDeviceRepository,
    FakeNodeRepository,
    make_device,
    make_hub,
    make_node,
)

_NOW = datetime(2026, 9, 21, tzinfo=timezone.utc)
STORE_ID = uuid4()
HUB_MAC = "AA:BB:CC:DD:EE:00"
NODE_MAC = "AA:BB:CC:DD:EE:01"


@pytest.fixture()
def state() -> FakeDeviceRepository:
    return FakeDeviceRepository()


@pytest.fixture()
def node_repository(state) -> FakeNodeRepository:
    return FakeNodeRepository(state)


@pytest.fixture()
def ledger() -> FakeDeviceLedgerRepository:
    return FakeDeviceLedgerRepository()


@pytest.fixture()
def service(node_repository, ledger) -> NodePlacementService:
    return NodePlacementService(node_repository, RegistryGate(ledger), HubWhitelistService())


def _register_node(ledger, mac: str = NODE_MAC, device_type: str = "SENSOR_NODE", **overrides):
    ledger.devices[mac] = make_device(mac_address=mac, device_type=device_type, **overrides)


class TestAttachRejectsThroughTheSharedGate:
    """B1 공유 게이트를 그대로 탄다 — 미등록·폐기는 `NodePlacementService` 가 새로 판정하지 않는다."""

    def test_unregistered_mac_is_rejected(self, service, state):
        hub = make_hub(store_id=STORE_ID, mac_address=HUB_MAC)
        state.hubs[hub.id] = hub

        with pytest.raises(AppException) as exc:
            service.attach(store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC, limit=12, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.DEVICE_NOT_REGISTERED

    def test_retired_node_is_rejected(self, service, state, ledger):
        hub = make_hub(store_id=STORE_ID, mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        _register_node(ledger, retired_at=_NOW)

        with pytest.raises(AppException) as exc:
            service.attach(store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC, limit=12, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.DEVICE_RETIRED

    def test_a_hub_registered_device_is_rejected_as_a_type_mismatch(self, service, state, ledger):
        hub = make_hub(store_id=STORE_ID, mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        _register_node(ledger, device_type="HUB")

        with pytest.raises(AppException) as exc:
            service.attach(store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC, limit=12, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.DEVICE_TYPE_MISMATCH


class TestAttachRecheckRejectsARaceRetirement:
    """검수 지적 #2(2단계) — 게이트 통과 **뒤** 원자 락 안에서 폐기가 다시 잡힌다.

    게이트(`RegistryGate`)는 대장을 잠금 없이 별도 트랜잭션에서 읽는다 — 그 판정과
    저장소 원자의 락 사이에 다른 트랜잭션이 그 물건을 폐기하면, 게이트만으로는 이미
    폐기된 물건이 배치되는 창이 있었다. 여기서는 그 창을 시뮬레이션한다 — 대장(원장)에는
    아직 "폐기 안 됨"으로 등록해 두어 게이트를 통과시키고, 저장소 원자가 락 안에서 다시
    읽는 값(`state.retired_node_macs`)만 "폐기됨"으로 표시해 재확인 경로가 실제로
    걸리는지를 잰다.
    """

    def test_a_device_retired_between_the_gate_and_the_lock_is_still_rejected(self, service, state, ledger):
        hub = make_hub(store_id=STORE_ID, mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        _register_node(ledger)  # 대장은 "폐기 안 됨" — 게이트를 통과한다
        state.retired_node_macs.add(NODE_MAC)  # 원자가 락 안에서 다시 읽는 값은 "폐기됨"

        with pytest.raises(AppException) as exc:
            service.attach(store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC, limit=12, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.DEVICE_RETIRED
        assert NODE_MAC not in [n.mac_address for n in state.nodes.values()]


class TestAttachPlacesANewNode:
    def test_a_brand_new_mac_is_placed_under_the_hub(self, service, state, ledger):
        hub = make_hub(store_id=STORE_ID, mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        _register_node(ledger)

        outcome = service.attach(store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC, limit=12, now=_NOW)

        node = outcome.node

        assert node.hub_id == hub.id
        assert node.mac_address == NODE_MAC
        assert node.status is DeviceStatus.PROVISIONING
        assert node.last_seen_at is None
        assert state.nodes[node.id].hub_id == hub.id

    def test_the_node_type_comes_from_the_ledger_not_a_caller_argument(self, service, state, ledger):
        hub = make_hub(store_id=STORE_ID, mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        _register_node(ledger, device_type="IR_NODE")

        outcome = service.attach(store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC, limit=12, now=_NOW)

        node = outcome.node

        assert node.node_type == "IR_NODE"


class TestAttachEnforcesTheCapacityLimit:
    def _hub_with_n_nodes(self, state, n: int):
        hub = make_hub(store_id=STORE_ID, mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        for i in range(n):
            existing = make_node(hub.id, mac_address=f"AA:BB:CC:DD:EE:{10 + i:02X}")
            state.nodes[existing.id] = existing
        return hub

    def test_the_thirteenth_node_is_rejected_at_the_default_limit(self, service, state, ledger):
        hub = self._hub_with_n_nodes(state, 12)
        _register_node(ledger)

        with pytest.raises(AppException) as exc:
            service.attach(store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC, limit=12, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED

    def test_the_twelfth_node_is_accepted_at_the_default_limit(self, service, state, ledger):
        hub = self._hub_with_n_nodes(state, 11)
        _register_node(ledger)

        outcome = service.attach(store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC, limit=12, now=_NOW)

        node = outcome.node

        assert node.hub_id == hub.id

    def test_a_narrower_capacity_limit_is_enforced_too(self, service, state, ledger):
        hub = self._hub_with_n_nodes(state, 5)
        _register_node(ledger)

        with pytest.raises(AppException) as exc:
            service.attach(store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC, limit=5, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED

    def test_a_zero_limit_rejects_any_new_node(self, service, state, ledger):
        hub = make_hub(store_id=STORE_ID, mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        _register_node(ledger)

        with pytest.raises(AppException) as exc:
            service.attach(store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC, limit=0, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED


class TestAttachToAnotherHubsNode:
    """다른 허브에 이미 있는 노드 — 다른 매장이면 거부, 같은 매장이면 이동(최종 검수 결정 C)."""

    def test_a_node_under_a_different_store_hub_is_rejected(self, service, state, ledger):
        other_store_id = uuid4()
        other_hub = make_hub(store_id=other_store_id, mac_address="AA:BB:CC:DD:EE:99", name="지점 B 허브")
        target_hub = make_hub(store_id=STORE_ID, mac_address=HUB_MAC)
        state.hubs[other_hub.id] = other_hub
        state.hubs[target_hub.id] = target_hub
        state.store_names[other_store_id] = "지점 B"
        existing = make_node(other_hub.id, mac_address=NODE_MAC)
        state.nodes[existing.id] = existing
        _register_node(ledger)

        with pytest.raises(AppException) as exc:
            service.attach(store_id=STORE_ID, hub_id=target_hub.id, mac_address=NODE_MAC, limit=12, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.NODE_PLACED_ON_OTHER_HUB
        # 원래 허브 소속이 그대로다 — 실패한 시도가 기존 배치를 흔들지 않는다.
        assert state.nodes[existing.id].hub_id == other_hub.id
        # 검수 지적 #2(최종) — 설계 §12 "409 + 허브" 약속. 어느 허브·어느 노드인지가
        # detail 에 실려야 화면이 "다른 허브에 있다"만이 아니라 "어디"까지 보여줄 수 있다.
        assert str(other_hub.id) in exc.value.detail
        assert str(existing.id) in exc.value.detail
        # 최종 검수 지적(중간, 3번) — 사람 말로 어느 매장·허브인지, 다음 행동까지.
        assert "지점 B" in exc.value.detail
        assert "지점 B 허브" in exc.value.detail
        assert "먼저 정리" in exc.value.detail

    def test_a_node_under_a_same_store_hub_is_moved_not_rejected(self, service, state, ledger):
        """최종 검수 결정(C) — 같은 매장의 다른 허브에 있으면 409 대신 옮긴다."""
        old_hub = make_hub(store_id=STORE_ID, mac_address="AA:BB:CC:DD:EE:99")
        new_hub = make_hub(store_id=STORE_ID, mac_address=HUB_MAC)
        state.hubs[old_hub.id] = old_hub
        state.hubs[new_hub.id] = new_hub
        aircon_id = uuid4()
        existing = make_node(old_hub.id, mac_address=NODE_MAC, aircon_id=aircon_id, last_seen_at=_NOW)
        state.nodes[existing.id] = existing
        _register_node(ledger)

        outcome = service.attach(
            store_id=STORE_ID, hub_id=new_hub.id, mac_address=NODE_MAC, limit=12, now=_NOW
        )

        assert outcome.moved_from_hub_id == old_hub.id
        assert outcome.node.id == existing.id  # 같은 행 — 새로 만든 게 아니다
        assert outcome.node.hub_id == new_hub.id
        assert outcome.node.aircon_id == aircon_id  # 에어컨 페어링은 안 건드린다
        assert outcome.node.last_seen_at == _NOW  # 이력(보고 시각)도 그대로
        assert state.nodes[existing.id].hub_id == new_hub.id

    def test_moving_still_enforces_the_new_hubs_capacity_limit(self, service, state, ledger):
        """옛 허브 쪽은 줄어들 뿐이므로 상관없지만, 새 허브 쪽 한도는 여전히 잰다."""
        old_hub = make_hub(store_id=STORE_ID, mac_address="AA:BB:CC:DD:EE:99")
        new_hub = make_hub(store_id=STORE_ID, mac_address=HUB_MAC)
        state.hubs[old_hub.id] = old_hub
        state.hubs[new_hub.id] = new_hub
        existing = make_node(old_hub.id, mac_address=NODE_MAC)
        state.nodes[existing.id] = existing
        for i in range(12):
            full = make_node(new_hub.id, mac_address=f"AA:BB:CC:DD:EE:{10 + i:02X}")
            state.nodes[full.id] = full
        _register_node(ledger)

        with pytest.raises(AppException) as exc:
            service.attach(store_id=STORE_ID, hub_id=new_hub.id, mac_address=NODE_MAC, limit=12, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED
        assert state.nodes[existing.id].hub_id == old_hub.id  # 거절됐으니 그대로다

    def test_a_node_under_an_unassigned_hub_is_moved_not_rejected(self, service, state, ledger):
        """최종 검수 지적(높음, 2번) — 매장에서 뗀 허브(`store_id IS NULL`)의 노드도 옮긴다.

        `HubService.unassign` 은 노드 행을 남긴 채 허브만 매장에서 뗀다. 그 상태에서
        `existing_hub_store_id`(=None) 를 `!= store_id`(항상 참, `store_id` 는 절대
        None 이 아니다)로 접으면 "다른 매장"으로 오판해 409 가 나고, 그 노드는 새
        허브에 배치도(409) 되돌리기도(HUB_NOT_FOUND, 미보고가 아니라도) 안 되는
        교착에 빠진다. 미배정 허브는 **어느 매장에도 안 속하므로** 다른 매장을
        침범하지 않는다 — 그래서 이동을 허용한다.
        """
        old_hub = make_hub(store_id=None, mac_address="AA:BB:CC:DD:EE:99")  # 매장에서 뗀 허브
        new_hub = make_hub(store_id=STORE_ID, mac_address=HUB_MAC)
        state.hubs[old_hub.id] = old_hub
        state.hubs[new_hub.id] = new_hub
        aircon_id = uuid4()
        existing = make_node(old_hub.id, mac_address=NODE_MAC, aircon_id=aircon_id, last_seen_at=_NOW)
        state.nodes[existing.id] = existing
        _register_node(ledger)

        outcome = service.attach(
            store_id=STORE_ID, hub_id=new_hub.id, mac_address=NODE_MAC, limit=12, now=_NOW
        )

        assert outcome.moved_from_hub_id == old_hub.id
        assert outcome.node.id == existing.id
        assert outcome.node.hub_id == new_hub.id
        assert outcome.node.aircon_id == aircon_id
        assert state.nodes[existing.id].hub_id == new_hub.id


class TestAttachToTheSameHubIsIdempotent:
    def test_re_attaching_to_the_same_hub_returns_the_existing_row_without_error(
        self, service, state, ledger
    ):
        hub = make_hub(store_id=STORE_ID, mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        existing = make_node(hub.id, mac_address=NODE_MAC)
        state.nodes[existing.id] = existing
        _register_node(ledger)

        outcome = service.attach(store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC, limit=12, now=_NOW)

        node = outcome.node

        assert node.id == existing.id
        assert node.hub_id == hub.id

    def test_idempotent_re_attach_does_not_check_the_limit(self, service, state, ledger):
        """이미 그 허브 밑에 있는 노드는 한도가 이미 찬 상태여도 재배치가 통과한다."""
        hub = make_hub(store_id=STORE_ID, mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        existing = make_node(hub.id, mac_address=NODE_MAC)
        state.nodes[existing.id] = existing
        _register_node(ledger)

        outcome = service.attach(store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC, limit=0, now=_NOW)

        node = outcome.node

        assert node.id == existing.id


class TestUnplaceRemovesAnUnreportedNode:
    def test_an_unreported_node_is_deleted(self, service, state):
        hub = make_hub(store_id=STORE_ID, mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        node = make_node(hub.id, mac_address=NODE_MAC, last_seen_at=None)
        state.nodes[node.id] = node

        result = service.unplace(store_id=STORE_ID, hub_id=hub.id, node_id=node.id, now=_NOW)

        assert result.node_id == node.id
        assert node.id not in state.nodes

    def test_unpairing_an_aircon_paired_node_reports_the_unpaired_aircon(self, service, state):
        hub = make_hub(store_id=STORE_ID, mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        aircon_id = uuid4()
        node = make_node(hub.id, mac_address=NODE_MAC, aircon_id=aircon_id, last_seen_at=None)
        state.nodes[node.id] = node

        result = service.unplace(store_id=STORE_ID, hub_id=hub.id, node_id=node.id, now=_NOW)

        assert result.unpaired_aircon_id == aircon_id

    def test_unpairing_a_never_paired_node_reports_no_aircon(self, service, state):
        hub = make_hub(store_id=STORE_ID, mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        node = make_node(hub.id, mac_address=NODE_MAC, aircon_id=None, last_seen_at=None)
        state.nodes[node.id] = node

        result = service.unplace(store_id=STORE_ID, hub_id=hub.id, node_id=node.id, now=_NOW)

        assert result.unpaired_aircon_id is None


class TestUnplaceRejectsAReportedNode:
    def test_a_node_that_has_reported_cannot_be_removed(self, service, state):
        hub = make_hub(store_id=STORE_ID, mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        node = make_node(hub.id, mac_address=NODE_MAC, last_seen_at=_NOW)
        state.nodes[node.id] = node

        with pytest.raises(AppException) as exc:
            service.unplace(store_id=STORE_ID, hub_id=hub.id, node_id=node.id, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.NODE_ALREADY_REPORTED
        assert node.id in state.nodes  # 행이 안 지워진다

    def test_a_node_with_history_but_no_last_seen_still_cannot_be_removed(self, service, state):
        """`last_seen_at` 이 비어도 리딩/명령 이력이 있으면 못 뗀다."""
        hub = make_hub(store_id=STORE_ID, mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        node = make_node(hub.id, mac_address=NODE_MAC, last_seen_at=None)
        state.nodes[node.id] = node
        state.reported_node_ids.add(node.id)

        with pytest.raises(AppException) as exc:
            service.unplace(store_id=STORE_ID, hub_id=hub.id, node_id=node.id, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.NODE_ALREADY_REPORTED
        assert node.id in state.nodes


class TestUnplaceRejectsTheWrongHub:
    def test_a_node_that_does_not_belong_to_this_hub_is_not_connected(self, service, state):
        owning_hub = make_hub(store_id=STORE_ID, mac_address=HUB_MAC)
        other_hub = make_hub(store_id=STORE_ID, mac_address="AA:BB:CC:DD:EE:99")
        state.hubs[owning_hub.id] = owning_hub
        state.hubs[other_hub.id] = other_hub
        node = make_node(owning_hub.id, mac_address=NODE_MAC, last_seen_at=None)
        state.nodes[node.id] = node

        with pytest.raises(AppException) as exc:
            service.unplace(store_id=STORE_ID, hub_id=other_hub.id, node_id=node.id, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.NODE_NOT_CONNECTED
        assert node.id in state.nodes

    def test_an_unknown_node_id_is_not_connected(self, service, state):
        hub = make_hub(store_id=STORE_ID, mac_address=HUB_MAC)
        state.hubs[hub.id] = hub

        with pytest.raises(AppException) as exc:
            service.unplace(store_id=STORE_ID, hub_id=hub.id, node_id=uuid4(), now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.NODE_NOT_CONNECTED


class TestStoreBoundaryIsClosedInTheAtomicItself:
    """최종 검수 정정(B) — 매장 경계가 usecase 확인만이 아니라 원자 안에서도 닫힌다.

    `NodePlacementService` 는 그 재확인을 저장소 원자(`NodeRepository.attach`/
    `delete_if_unreported`)의 락 술어에 맡긴다 — 이 서비스 레벨에서는 `store_id` 를
    그대로 전달만 해도, 저장소(fake 는 `hub.store_id == store_id` 로 흉내낸다)가 안
    맞으면 `HUB_NOT_FOUND` 로 거절한다는 것을 잰다. 실 DB 락 경합까지 재는 자리는
    `tests/integration/test_hub_whitelist_node_repository_db.py` 다.
    """

    def test_attach_with_the_wrong_store_id_is_hub_not_found(self, service, state, ledger):
        other_store_id = uuid4()
        hub = make_hub(store_id=STORE_ID, mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        _register_node(ledger)

        with pytest.raises(AppException) as exc:
            service.attach(store_id=other_store_id, hub_id=hub.id, mac_address=NODE_MAC, limit=12, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.HUB_NOT_FOUND
        assert NODE_MAC not in [n.mac_address for n in state.nodes.values()]

    def test_unplace_with_the_wrong_store_id_is_hub_not_found(self, service, state):
        other_store_id = uuid4()
        hub = make_hub(store_id=STORE_ID, mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        node = make_node(hub.id, mac_address=NODE_MAC, last_seen_at=None)
        state.nodes[node.id] = node

        with pytest.raises(AppException) as exc:
            service.unplace(store_id=other_store_id, hub_id=hub.id, node_id=node.id, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.HUB_NOT_FOUND
        assert node.id in state.nodes  # 안 지워진다 — HUB_NOT_FOUND 는 삭제 시도 전이다
