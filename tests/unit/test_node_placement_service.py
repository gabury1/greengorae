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
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub

        with pytest.raises(AppException) as exc:
            service.attach(hub_id=hub.id, mac_address=NODE_MAC, limit=12, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.DEVICE_NOT_REGISTERED

    def test_retired_node_is_rejected(self, service, state, ledger):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        _register_node(ledger, retired_at=_NOW)

        with pytest.raises(AppException) as exc:
            service.attach(hub_id=hub.id, mac_address=NODE_MAC, limit=12, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.DEVICE_RETIRED

    def test_a_hub_registered_device_is_rejected_as_a_type_mismatch(self, service, state, ledger):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        _register_node(ledger, device_type="HUB")

        with pytest.raises(AppException) as exc:
            service.attach(hub_id=hub.id, mac_address=NODE_MAC, limit=12, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.DEVICE_TYPE_MISMATCH


class TestAttachPlacesANewNode:
    def test_a_brand_new_mac_is_placed_under_the_hub(self, service, state, ledger):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        _register_node(ledger)

        node = service.attach(hub_id=hub.id, mac_address=NODE_MAC, limit=12, now=_NOW)

        assert node.hub_id == hub.id
        assert node.mac_address == NODE_MAC
        assert node.status is DeviceStatus.PROVISIONING
        assert node.last_seen_at is None
        assert state.nodes[node.id].hub_id == hub.id

    def test_the_node_type_comes_from_the_ledger_not_a_caller_argument(self, service, state, ledger):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        _register_node(ledger, device_type="IR_NODE")

        node = service.attach(hub_id=hub.id, mac_address=NODE_MAC, limit=12, now=_NOW)

        assert node.node_type == "IR_NODE"


class TestAttachEnforcesTheCapacityLimit:
    def _hub_with_n_nodes(self, state, n: int):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        for i in range(n):
            existing = make_node(hub.id, mac_address=f"AA:BB:CC:DD:EE:{10 + i:02X}")
            state.nodes[existing.id] = existing
        return hub

    def test_the_thirteenth_node_is_rejected_at_the_default_limit(self, service, state, ledger):
        hub = self._hub_with_n_nodes(state, 12)
        _register_node(ledger)

        with pytest.raises(AppException) as exc:
            service.attach(hub_id=hub.id, mac_address=NODE_MAC, limit=12, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED

    def test_the_twelfth_node_is_accepted_at_the_default_limit(self, service, state, ledger):
        hub = self._hub_with_n_nodes(state, 11)
        _register_node(ledger)

        node = service.attach(hub_id=hub.id, mac_address=NODE_MAC, limit=12, now=_NOW)

        assert node.hub_id == hub.id

    def test_a_narrower_capacity_limit_is_enforced_too(self, service, state, ledger):
        hub = self._hub_with_n_nodes(state, 5)
        _register_node(ledger)

        with pytest.raises(AppException) as exc:
            service.attach(hub_id=hub.id, mac_address=NODE_MAC, limit=5, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED

    def test_a_zero_limit_rejects_any_new_node(self, service, state, ledger):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        _register_node(ledger)

        with pytest.raises(AppException) as exc:
            service.attach(hub_id=hub.id, mac_address=NODE_MAC, limit=0, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED


class TestAttachToAnotherHubsNode:
    def test_a_node_already_under_a_different_hub_is_rejected(self, service, state, ledger):
        other_hub = make_hub(mac_address="AA:BB:CC:DD:EE:99")
        target_hub = make_hub(mac_address=HUB_MAC)
        state.hubs[other_hub.id] = other_hub
        state.hubs[target_hub.id] = target_hub
        existing = make_node(other_hub.id, mac_address=NODE_MAC)
        state.nodes[existing.id] = existing
        _register_node(ledger)

        with pytest.raises(AppException) as exc:
            service.attach(hub_id=target_hub.id, mac_address=NODE_MAC, limit=12, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.NODE_ASSIGNED_TO_OTHER_HUB
        # 원래 허브 소속이 그대로다 — 실패한 시도가 기존 배치를 흔들지 않는다.
        assert state.nodes[existing.id].hub_id == other_hub.id


class TestAttachToTheSameHubIsIdempotent:
    def test_re_attaching_to_the_same_hub_returns_the_existing_row_without_error(
        self, service, state, ledger
    ):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        existing = make_node(hub.id, mac_address=NODE_MAC)
        state.nodes[existing.id] = existing
        _register_node(ledger)

        node = service.attach(hub_id=hub.id, mac_address=NODE_MAC, limit=12, now=_NOW)

        assert node.id == existing.id
        assert node.hub_id == hub.id

    def test_idempotent_re_attach_does_not_check_the_limit(self, service, state, ledger):
        """이미 그 허브 밑에 있는 노드는 한도가 이미 찬 상태여도 재배치가 통과한다."""
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        existing = make_node(hub.id, mac_address=NODE_MAC)
        state.nodes[existing.id] = existing
        _register_node(ledger)

        node = service.attach(hub_id=hub.id, mac_address=NODE_MAC, limit=0, now=_NOW)

        assert node.id == existing.id


class TestUnplaceRemovesAnUnreportedNode:
    def test_an_unreported_node_is_deleted(self, service, state):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        node = make_node(hub.id, mac_address=NODE_MAC, last_seen_at=None)
        state.nodes[node.id] = node

        result = service.unplace(hub_id=hub.id, node_id=node.id, now=_NOW)

        assert result.node_id == node.id
        assert node.id not in state.nodes

    def test_unpairing_an_aircon_paired_node_reports_the_unpaired_aircon(self, service, state):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        aircon_id = uuid4()
        node = make_node(hub.id, mac_address=NODE_MAC, aircon_id=aircon_id, last_seen_at=None)
        state.nodes[node.id] = node

        result = service.unplace(hub_id=hub.id, node_id=node.id, now=_NOW)

        assert result.unpaired_aircon_id == aircon_id

    def test_unpairing_a_never_paired_node_reports_no_aircon(self, service, state):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        node = make_node(hub.id, mac_address=NODE_MAC, aircon_id=None, last_seen_at=None)
        state.nodes[node.id] = node

        result = service.unplace(hub_id=hub.id, node_id=node.id, now=_NOW)

        assert result.unpaired_aircon_id is None


class TestUnplaceRejectsAReportedNode:
    def test_a_node_that_has_reported_cannot_be_removed(self, service, state):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        node = make_node(hub.id, mac_address=NODE_MAC, last_seen_at=_NOW)
        state.nodes[node.id] = node

        with pytest.raises(AppException) as exc:
            service.unplace(hub_id=hub.id, node_id=node.id, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.NODE_ALREADY_REPORTED
        assert node.id in state.nodes  # 행이 안 지워진다

    def test_a_node_with_history_but_no_last_seen_still_cannot_be_removed(self, service, state):
        """`last_seen_at` 이 비어도 리딩/명령 이력이 있으면 못 뗀다."""
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        node = make_node(hub.id, mac_address=NODE_MAC, last_seen_at=None)
        state.nodes[node.id] = node
        state.reported_node_ids.add(node.id)

        with pytest.raises(AppException) as exc:
            service.unplace(hub_id=hub.id, node_id=node.id, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.NODE_ALREADY_REPORTED
        assert node.id in state.nodes


class TestUnplaceRejectsTheWrongHub:
    def test_a_node_that_does_not_belong_to_this_hub_is_not_connected(self, service, state):
        owning_hub = make_hub(mac_address=HUB_MAC)
        other_hub = make_hub(mac_address="AA:BB:CC:DD:EE:99")
        state.hubs[owning_hub.id] = owning_hub
        state.hubs[other_hub.id] = other_hub
        node = make_node(owning_hub.id, mac_address=NODE_MAC, last_seen_at=None)
        state.nodes[node.id] = node

        with pytest.raises(AppException) as exc:
            service.unplace(hub_id=other_hub.id, node_id=node.id, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.NODE_NOT_CONNECTED
        assert node.id in state.nodes

    def test_an_unknown_node_id_is_not_connected(self, service, state):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub

        with pytest.raises(AppException) as exc:
            service.unplace(hub_id=hub.id, node_id=uuid4(), now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.NODE_NOT_CONNECTED
