"""`RegistryGateService.require_in_registry` 단위 테스트 — 허브·노드 두 창구가 같은 인스턴스를 탄다.

이 게이트는 `DeviceAssignmentService`(기기가 스스로 보고할 때)와 `NodePlacementService`
(사람이 노드를 허브에 배치할 때)가 공유한다. 여기서 재는
것은 **판정이 하나라는 것 자체** — 허브 게이트(`expected=DeviceType.HUB`)와 노드 게이트
(`expected=frozenset({SENSOR_NODE, IR_NODE})`)가 같은 실패 사유(미등록·폐기·종류불일치)를
같은 예외로 낸다.
"""

from datetime import datetime, timezone

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.domain.services.device.registry_gate_service import RegistryGateService
from tests.conftest import FakeDeviceLedgerRepository, make_device

_NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
HUB_MAC = "AA:BB:CC:DD:EE:00"
NODE_MAC = "AA:BB:CC:DD:EE:01"
_NODE_KINDS = frozenset({DeviceType.SENSOR_NODE, DeviceType.IR_NODE})


@pytest.fixture()
def ledger() -> FakeDeviceLedgerRepository:
    return FakeDeviceLedgerRepository()


@pytest.fixture()
def gate(ledger) -> RegistryGateService:
    return RegistryGateService(ledger)


class TestSharedGateAcceptsTheRightKind:
    """정상 — 허브 게이트와 노드 게이트가 각자의 종류를 통과시킨다."""

    def test_hub_gate_accepts_a_registered_hub(self, ledger, gate):
        ledger.devices[HUB_MAC] = make_device(mac_address=HUB_MAC, device_type="HUB")

        device = gate.require_in_registry(HUB_MAC, expected=DeviceType.HUB, role="hub")

        assert device.mac_address.value == HUB_MAC

    @pytest.mark.parametrize("device_type", ["SENSOR_NODE", "IR_NODE"])
    def test_node_gate_accepts_either_node_kind(self, ledger, gate, device_type):
        ledger.devices[NODE_MAC] = make_device(mac_address=NODE_MAC, device_type=device_type)

        device = gate.require_in_registry(NODE_MAC, expected=_NODE_KINDS, role="node")

        assert device.device_type == device_type


class TestSharedGateRejectsTheSameWayForBothCallers:
    """두 창구가 같은 함수를 타므로 실패 사유도 같은 예외로 난다."""

    @pytest.mark.parametrize(
        "expected,role",
        [(DeviceType.HUB, "hub"), (_NODE_KINDS, "node")],
        ids=["hub_gate", "node_gate"],
    )
    def test_unregistered_mac_is_rejected(self, ledger, gate, expected, role):
        with pytest.raises(AppException) as exc:
            gate.require_in_registry(HUB_MAC, expected=expected, role=role)

        assert exc.value.error_code is DeviceErrorCode.DEVICE_NOT_REGISTERED

    @pytest.mark.parametrize(
        "expected,role",
        [(DeviceType.HUB, "hub"), (_NODE_KINDS, "node")],
        ids=["hub_gate", "node_gate"],
    )
    def test_malformed_mac_is_rejected_as_unregistered(self, ledger, gate, expected, role):
        with pytest.raises(AppException) as exc:
            gate.require_in_registry("not-a-mac", expected=expected, role=role)

        assert exc.value.error_code is DeviceErrorCode.DEVICE_NOT_REGISTERED

    def test_retired_hub_is_rejected(self, ledger, gate):
        ledger.devices[HUB_MAC] = make_device(mac_address=HUB_MAC, device_type="HUB", retired_at=_NOW)

        with pytest.raises(AppException) as exc:
            gate.require_in_registry(HUB_MAC, expected=DeviceType.HUB, role="hub")

        assert exc.value.error_code is DeviceErrorCode.DEVICE_RETIRED

    def test_retired_node_is_rejected(self, ledger, gate):
        ledger.devices[NODE_MAC] = make_device(
            mac_address=NODE_MAC, device_type="SENSOR_NODE", retired_at=_NOW
        )

        with pytest.raises(AppException) as exc:
            gate.require_in_registry(NODE_MAC, expected=_NODE_KINDS, role="node")

        assert exc.value.error_code is DeviceErrorCode.DEVICE_RETIRED

    def test_hub_gate_rejects_a_node_registered_device(self, ledger, gate):
        """대장이 노드라고 적어 둔 것을 허브라고 보고해 오면 종류 불일치다."""
        ledger.devices[HUB_MAC] = make_device(mac_address=HUB_MAC, device_type="SENSOR_NODE")

        with pytest.raises(AppException) as exc:
            gate.require_in_registry(HUB_MAC, expected=DeviceType.HUB, role="hub")

        assert exc.value.error_code is DeviceErrorCode.DEVICE_TYPE_MISMATCH

    def test_node_gate_rejects_a_hub_registered_device(self, ledger, gate):
        """대장이 허브라고 적어 둔 것을 노드 종류로 보고해 오면 집합 밖이라 불일치다."""
        ledger.devices[NODE_MAC] = make_device(mac_address=NODE_MAC, device_type="HUB")

        with pytest.raises(AppException) as exc:
            gate.require_in_registry(NODE_MAC, expected=_NODE_KINDS, role="node")

        assert exc.value.error_code is DeviceErrorCode.DEVICE_TYPE_MISMATCH

    def test_rejection_logs_the_mac_and_the_reason(self, ledger, gate, caplog):
        """거부가 관측 가능해야 한다 — 허브 호출부가 예외를 삼키므로 로그가 유일한 흔적이다."""
        with caplog.at_level("INFO"):
            with pytest.raises(AppException):
                gate.require_in_registry(HUB_MAC, expected=DeviceType.HUB, role="hub")

        obs = [getattr(r, "_obs", None) for r in caplog.records]
        rejected = [o for o in obs if o and o.get("event") == "device_announce_rejected"]
        assert rejected, "거부가 구조화 로그에 안 남았다 — 밖에서 원인을 못 가린다"
        assert rejected[0]["payload"] == {"mac_address": HUB_MAC, "role": "hub", "reason": "unregistered"}
