"""DeviceAssignmentService 단위 테스트 — 배치(`hubs`·`nodes`)를 만드는 자리.

이 서비스는 **기기가 스스로 보고해 올 때**(`announce`) 배치 줄을 세우거나 갱신한다. 사람이
누르는 창구가 아니라 펌웨어가 여는 경로이므로, 여기서 통과시킨 것은 아무도 다시 안 본다.

두 축을 잰다.

- **upsert 의 멱등** — 같은 MAC 이 다시 보고해 와도 줄이 늘지 않고, 운영자가 정한 값
  (페어링·설치 정보)이 하트비트에 덮이지 않는다.
- **대장 게이트** — 대장에 없거나 폐기된 MAC 은 배치 줄을 못 만든다. 예외만 재면 저장한
  뒤에 던지는 구현도 통과하므로, `hubs`/`nodes` 가 안 늘어나는 것까지 함께 잰다.

NOTE 이름이 2026-08-13 에 바뀌었다(`register` → `assign`). *등록*은 이제 대장에 물건을
올리는 것을 뜻하고, 이 서비스가 하는 일은 그 물건을 매장에 **배정**하는 것이다.
"""

from uuid import uuid4

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.services.device.device_assignment_service import DeviceAssignmentService
from app.core.domain.services.device.registry_gate_service import RegistryGateService
from tests.conftest import make_device, make_hub

from datetime import datetime, timezone

_NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)

HUB_MAC = "AA:BB:CC:DD:EE:00"
NODE_MAC = "AA:BB:CC:DD:EE:01"


def _register(fake_device_ledger, mac: str, device_type: str, **overrides) -> None:
    """대장에 물건 한 줄을 올린다 — 게이트를 지나려면 이것이 먼저다."""
    fake_device_ledger.devices[mac] = make_device(mac_address=mac, device_type=device_type, **overrides)


class TestDeviceAssignmentService:
    """보고가 배치 줄을 세우고 갱신하는 경로 — 처음 오는 MAC 과 다시 오는 MAC."""

    def test_upsert_hub_new(
        self,
        device_assignment_service: DeviceAssignmentService,
        fake_repo,
        fake_device_ledger,
    ):
        """새 MAC 주소의 허브는 생성되며 name=MAC, firmware='unknown', store_id=None."""
        _register(fake_device_ledger, HUB_MAC, "HUB")

        result = device_assignment_service.upsert_hub(HUB_MAC, now=_NOW)

        assert result.mac_address == HUB_MAC
        assert result.name == HUB_MAC
        assert result.firmware_version == "unknown"
        assert result.store_id is None
        # fake_repo에도 저장되어 있어야 함
        assert len(fake_repo.hubs) == 1

    def test_upsert_hub_existing(
        self,
        device_assignment_service: DeviceAssignmentService,
        fake_repo,
        fake_device_ledger,
    ):
        """이미 존재하는 MAC의 허브는 store_id와 name이 변경되지 않고 last_seen_at만 갱신된다."""
        _register(fake_device_ledger, HUB_MAC, "HUB")
        store_id = uuid4()
        hub = make_hub(store_id=store_id, mac_address=HUB_MAC, name="커스텀 이름")
        fake_repo.hubs[hub.id] = hub
        fake_repo._hub_mac_index[hub.mac_address] = hub.id
        original_last_seen = hub.last_seen_at

        result = device_assignment_service.upsert_hub(HUB_MAC, now=_NOW)

        assert result.store_id == store_id
        assert result.name == "커스텀 이름"
        assert result.last_seen_at is not None
        assert result.last_seen_at >= original_last_seen

    def test_upsert_hub_and_node_new_node(
        self,
        device_assignment_service: DeviceAssignmentService,
        fake_repo,
        fake_device_ledger,
    ):
        """새 노드 MAC이면 생성되며 hub_id가 매칭되고 aircon_id=None, firmware='unknown'."""
        _register(fake_device_ledger, HUB_MAC, "HUB")
        _register(fake_device_ledger, NODE_MAC, "SENSOR_NODE")
        hub = make_hub(mac_address=HUB_MAC)
        fake_repo.hubs[hub.id] = hub
        fake_repo._hub_mac_index[hub.mac_address] = hub.id

        _, result = device_assignment_service.upsert_hub_and_node(
            HUB_MAC,
            NODE_MAC,
            "SENSOR_NODE",
            now=_NOW,
        )

        assert result.hub_id == hub.id
        assert result.mac_address == NODE_MAC
        assert result.node_type == "SENSOR_NODE"
        assert result.aircon_id is None
        assert result.firmware_version == "unknown"
        assert len(fake_repo.nodes) == 1

    def test_upsert_hub_and_node_existing_node(
        self,
        device_assignment_service: DeviceAssignmentService,
        fake_repo,
        fake_device_ledger,
    ):
        """이미 존재하는 노드 MAC이면 aircon_id가 유지되고 last_seen_at만 갱신된다."""
        _register(fake_device_ledger, HUB_MAC, "HUB")
        _register(fake_device_ledger, NODE_MAC, "SENSOR_NODE")
        hub = make_hub(mac_address=HUB_MAC)
        fake_repo.hubs[hub.id] = hub
        fake_repo._hub_mac_index[hub.mac_address] = hub.id

        aircon_id = uuid4()
        # 기존 노드를 직접 넣기
        from tests.conftest import make_node

        node = make_node(
            hub_id=hub.id,
            aircon_id=aircon_id,
            mac_address=NODE_MAC,
            node_type="SENSOR_NODE",
        )
        fake_repo.nodes[node.id] = node
        original_last_seen = node.last_seen_at

        _, result = device_assignment_service.upsert_hub_and_node(
            HUB_MAC,
            NODE_MAC,
            "SENSOR_NODE",
            now=_NOW,
        )

        assert result.aircon_id == aircon_id
        assert result.last_seen_at >= original_last_seen


class TestAnnounceGate:
    """대장에 없는 물건은 배치 줄을 못 만든다 — 이 판의 목적 ②.

    NOTE **`hubs`/`nodes` 가 안 늘어나는 것까지 잰다.** 예외만 재면 저장 뒤에 던지는 구현도
    통과하고, 그 구현은 유일한 호출부(`ReportService`)가 예외를 삼키므로 프로덕션에서
    조용히 줄을 만든다.
    """

    def test_unregistered_hub_is_rejected(
        self,
        device_assignment_service: DeviceAssignmentService,
        fake_repo,
    ):
        with pytest.raises(AppException) as exc:
            device_assignment_service.upsert_hub(HUB_MAC, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.DEVICE_NOT_REGISTERED
        assert fake_repo.hubs == {}

    def test_unregistered_node_is_rejected_but_the_hub_is_still_announced(
        self,
        device_assignment_service: DeviceAssignmentService,
        fake_repo,
        fake_device_ledger,
    ):
        """상위 허브가 멀쩡해도 노드가 대장에 없으면 거부다. 대장을 지난 허브의 갱신은 남는다."""
        _register(fake_device_ledger, HUB_MAC, "HUB")
        hub = make_hub(mac_address=HUB_MAC, last_seen_at=_NOW)
        fake_repo.hubs[hub.id] = hub
        fake_repo._hub_mac_index[hub.mac_address] = hub.id

        with pytest.raises(AppException) as exc:
            device_assignment_service.upsert_hub_and_node(HUB_MAC, NODE_MAC, "SENSOR_NODE", now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.DEVICE_NOT_REGISTERED
        assert fake_repo.nodes == {}
        assert fake_repo.hubs[hub.id].last_seen_at > hub.last_seen_at

    def test_retired_device_does_not_quietly_come_back(
        self,
        device_assignment_service: DeviceAssignmentService,
        fake_repo,
        fake_device_ledger,
    ):
        """폐기 표시가 찍힌 물건을 다시 꽂아도 배치 줄이 안 산다(설계 결정 Q3).

        존재만 보는 게이트였으면 여기서 초록이 된다 — 그게 이 테스트가 있는 이유다.
        """
        _register(fake_device_ledger, HUB_MAC, "HUB", retired_at=_NOW)

        with pytest.raises(AppException) as exc:
            device_assignment_service.upsert_hub(HUB_MAC, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.DEVICE_RETIRED
        assert fake_repo.hubs == {}

    def test_retired_node_is_rejected_too(
        self,
        device_assignment_service: DeviceAssignmentService,
        fake_repo,
        fake_device_ledger,
    ):
        _register(fake_device_ledger, HUB_MAC, "HUB")
        _register(fake_device_ledger, NODE_MAC, "SENSOR_NODE", retired_at=_NOW)
        hub = make_hub(mac_address=HUB_MAC)
        fake_repo.hubs[hub.id] = hub
        fake_repo._hub_mac_index[hub.mac_address] = hub.id

        with pytest.raises(AppException) as exc:
            device_assignment_service.upsert_hub_and_node(HUB_MAC, NODE_MAC, "SENSOR_NODE", now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.DEVICE_RETIRED
        assert fake_repo.nodes == {}

    def test_firmware_spelling_still_finds_the_registered_device(
        self,
        device_assignment_service: DeviceAssignmentService,
        fake_device_ledger,
    ):
        """펌웨어 표기(`aabbccddee00`)로 와도 canonical 로 접혀 대장을 찾는다.

        게이트가 원문으로 조회하면 **등록된 기기가 통째로 막힌다** — 회귀 0 이 깨지는
        가장 큰 갈래다(토픽은 콜론 없는 소문자다: `common/mac.py` 의 펌웨어 계약).
        """
        _register(fake_device_ledger, HUB_MAC, "HUB")

        result = device_assignment_service.upsert_hub("aabbccddee00", now=_NOW)

        # 배치 줄의 MAC 은 **보고해 온 표기 그대로다** — 게이트는 조회만 접고 저장값을
        # 손대지 않는다. 표기를 접어 저장하는 것은 이 항목의 범위 밖이고, 그 자리는
        # `hubs.mac_address` 의 대장 FK 가 이미 재고 있다.
        assert result.mac_address == "aabbccddee00"

    def test_malformed_mac_is_rejected_as_unregistered(
        self,
        device_assignment_service: DeviceAssignmentService,
        fake_repo,
    ):
        """MAC 이 아닌 문자열은 어떤 대장 줄과도 못 맞는다 — 500 이 아니라 도메인 에러다."""
        with pytest.raises(AppException) as exc:
            device_assignment_service.upsert_hub("not-a-mac", now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.DEVICE_NOT_REGISTERED
        assert fake_repo.hubs == {}

    def test_rejection_logs_the_mac_and_the_reason(
        self,
        device_assignment_service: DeviceAssignmentService,
        caplog,
    ):
        """거부가 관측 가능해야 한다 — 호출부가 예외를 삼키므로 로그가 유일한 흔적이다."""
        with caplog.at_level("INFO"):
            with pytest.raises(AppException):
                device_assignment_service.upsert_hub(HUB_MAC, now=_NOW)

        obs = [getattr(r, "_obs", None) for r in caplog.records]
        rejected = [o for o in obs if o and o.get("event") == "device_announce_rejected"]
        assert rejected, "거부가 구조화 로그에 안 남았다 — 밖에서 원인을 못 가린다"
        assert rejected[0]["payload"]["mac_address"] == HUB_MAC
        assert rejected[0]["payload"]["reason"] == "unregistered"
        assert rejected[0]["payload"]["role"] == "hub"


class TestUpsertNodeHubMismatch:
    """`announce` 의 `None`(다른 허브가 이미 주인) 을 `NODE_HUB_MISMATCH` 로 번역한다.

    이 번역이 없으면 `ReportService` 가 `node=None` 으로 그냥 지나가 "등록 실패"와
    "소속 충돌"을 구분 못 하고 리딩만 조용히 버린다.
    """

    def test_a_node_owned_by_another_hub_raises_node_hub_mismatch(
        self,
        device_assignment_service: DeviceAssignmentService,
        fake_repo,
        fake_device_ledger,
    ):
        _register(fake_device_ledger, HUB_MAC, "HUB")
        _register(fake_device_ledger, NODE_MAC, "SENSOR_NODE")
        other_hub = make_hub(mac_address="AA:BB:CC:DD:EE:99")
        reporting_hub = make_hub(mac_address=HUB_MAC)
        for hub in (other_hub, reporting_hub):
            fake_repo.hubs[hub.id] = hub
            fake_repo._hub_mac_index[hub.mac_address] = hub.id
        from tests.conftest import make_node

        existing = make_node(hub_id=other_hub.id, mac_address=NODE_MAC, node_type="SENSOR_NODE")
        fake_repo.nodes[existing.id] = existing

        with pytest.raises(AppException) as exc:
            device_assignment_service.upsert_hub_and_node(HUB_MAC, NODE_MAC, "SENSOR_NODE", now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.NODE_HUB_MISMATCH
        # 소속이 안 바뀐다 — 원래 허브 그대로다.
        assert fake_repo.nodes[existing.id].hub_id == other_hub.id

    def test_the_mismatch_logs_the_mac_and_the_reporting_hub(
        self,
        device_assignment_service: DeviceAssignmentService,
        fake_repo,
        fake_device_ledger,
        caplog,
    ):
        _register(fake_device_ledger, HUB_MAC, "HUB")
        _register(fake_device_ledger, NODE_MAC, "SENSOR_NODE")
        other_hub = make_hub(mac_address="AA:BB:CC:DD:EE:99")
        reporting_hub = make_hub(mac_address=HUB_MAC)
        for hub in (other_hub, reporting_hub):
            fake_repo.hubs[hub.id] = hub
            fake_repo._hub_mac_index[hub.mac_address] = hub.id
        from tests.conftest import make_node

        existing = make_node(hub_id=other_hub.id, mac_address=NODE_MAC, node_type="SENSOR_NODE")
        fake_repo.nodes[existing.id] = existing

        with caplog.at_level("INFO"):
            with pytest.raises(AppException):
                device_assignment_service.upsert_hub_and_node(HUB_MAC, NODE_MAC, "SENSOR_NODE", now=_NOW)

        obs = [getattr(r, "_obs", None) for r in caplog.records]
        mismatched = [o for o in obs if o and o.get("event") == "node_report_hub_mismatch"]
        assert mismatched, "소속 충돌이 구조화 로그에 안 남았다"
        assert mismatched[0]["payload"] == {"mac_address": NODE_MAC, "reporting_hub_mac": HUB_MAC}
        assert mismatched[0]["log_group"] == "telemetry"

    def test_an_unassigned_node_does_not_get_claimed_by_a_report(
        self,
        device_assignment_service: DeviceAssignmentService,
        fake_repo,
        fake_device_ledger,
        caplog,
    ):
        """사람이 뗀 노드(`hub_id is None`)는 보고로 소속이 안 채워진다."""
        _register(fake_device_ledger, HUB_MAC, "HUB")
        _register(fake_device_ledger, NODE_MAC, "SENSOR_NODE")
        reporting_hub = make_hub(mac_address=HUB_MAC)
        fake_repo.hubs[reporting_hub.id] = reporting_hub
        fake_repo._hub_mac_index[reporting_hub.mac_address] = reporting_hub.id
        from tests.conftest import make_node

        existing = make_node(hub_id=None, mac_address=NODE_MAC, node_type="SENSOR_NODE")
        fake_repo.nodes[existing.id] = existing

        with caplog.at_level("INFO"):
            with pytest.raises(AppException) as exc:
                device_assignment_service.upsert_hub_and_node(HUB_MAC, NODE_MAC, "SENSOR_NODE", now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.NODE_HUB_MISMATCH
        assert fake_repo.nodes[existing.id].hub_id is None  # 여전히 무소속이다

        obs = [getattr(r, "_obs", None) for r in caplog.records]
        events = [o.get("event") for o in obs if o]
        assert "node_report_unassigned" in events
        assert "node_report_hub_mismatch" not in events  # 원인이 다르니 다른 이벤트다

    def test_reporting_to_the_same_hub_is_not_a_mismatch(
        self,
        device_assignment_service: DeviceAssignmentService,
        fake_repo,
        fake_device_ledger,
    ):
        """같은 허브의 재보고는 정상 갱신이다 — 회귀 방지(멱등 경로가 안 깨졌는지)."""
        _register(fake_device_ledger, HUB_MAC, "HUB")
        _register(fake_device_ledger, NODE_MAC, "SENSOR_NODE")
        hub = make_hub(mac_address=HUB_MAC)
        fake_repo.hubs[hub.id] = hub
        fake_repo._hub_mac_index[hub.mac_address] = hub.id
        from tests.conftest import make_node

        existing = make_node(hub_id=hub.id, mac_address=NODE_MAC, node_type="SENSOR_NODE")
        fake_repo.nodes[existing.id] = existing

        _, result = device_assignment_service.upsert_hub_and_node(HUB_MAC, NODE_MAC, "SENSOR_NODE", now=_NOW)

        assert result.hub_id == hub.id


class _Recording:
    """감싼 저장소의 메서드 호출을 `(이름, 메서드)` 로 한 줄에 모은다 — 순서를 재려고."""

    def __init__(self, inner, name: str, calls: list):
        self._inner = inner
        self._name = name
        self._calls = calls

    def __getattr__(self, attr):
        target = getattr(self._inner, attr)
        if not callable(target):
            return target

        def _call(*args, **kwargs):
            self._calls.append((self._name, attr))
            return target(*args, **kwargs)

        return _call


class TestUpsertHubAndNode:
    """보고 한 건의 허브 · 노드. 대장 확인 둘을 먼저 끝내고 쓰기 둘을 뒤에 몬다.

    부르는 쪽(`ReportService`)이 보고 한 건을 트랜잭션 하나로 묶으므로, 허브 행 잠금은
    허브 쓰기부터 커밋까지다. 읽기가 그 사이에 끼면 그만큼 잠금이 길어진다.
    """

    @pytest.fixture
    def recorded(self, fake_hub_repo, fake_node_repo, fake_device_ledger):
        calls: list = []
        service = DeviceAssignmentService(
            hub_repository=_Recording(fake_hub_repo, "hub", calls),
            node_repository=_Recording(fake_node_repo, "node", calls),
            registry_gate=RegistryGateService(_Recording(fake_device_ledger, "ledger", calls)),
        )
        return service, calls

    def test_both_ledger_checks_run_before_any_write_and_the_hub_is_not_read_again(
        self, recorded, fake_device_ledger
    ):
        service, calls = recorded
        _register(fake_device_ledger, HUB_MAC, "HUB")
        _register(fake_device_ledger, NODE_MAC, "SENSOR_NODE")

        hub, node = service.upsert_hub_and_node(HUB_MAC, NODE_MAC, "SENSOR_NODE", now=_NOW)

        assert calls == [("ledger", "find"), ("ledger", "find"), ("hub", "announce"), ("node", "announce")]
        assert node.hub_id == hub.id

    def test_a_rejected_hub_writes_nothing(self, recorded, fake_repo, fake_device_ledger):
        service, calls = recorded
        _register(fake_device_ledger, NODE_MAC, "SENSOR_NODE")

        with pytest.raises(AppException) as exc:
            service.upsert_hub_and_node(HUB_MAC, NODE_MAC, "SENSOR_NODE", now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.DEVICE_NOT_REGISTERED
        assert calls == [("ledger", "find")]
        assert fake_repo.hubs == {}
        assert fake_repo.nodes == {}

    def test_a_rejected_node_still_writes_a_first_seen_hub(self, recorded, fake_repo, fake_device_ledger):
        """노드가 거부돼도 대장을 지난 허브는 처음 보는 것이어도 줄이 선다 — 노드 줄만 없다."""
        service, calls = recorded
        _register(fake_device_ledger, HUB_MAC, "HUB")

        with pytest.raises(AppException) as exc:
            service.upsert_hub_and_node(HUB_MAC, NODE_MAC, "SENSOR_NODE", now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.DEVICE_NOT_REGISTERED
        assert calls == [("ledger", "find"), ("ledger", "find"), ("hub", "announce")]
        assert [h.mac_address for h in fake_repo.hubs.values()] == [HUB_MAC]
        assert fake_repo.nodes == {}

    def test_an_unknown_node_type_still_writes_the_hub(self, recorded, fake_repo, fake_device_ledger):
        """어휘 밖 종류는 대장 확인 전에 `ValueError` 다 — 그래도 허브 갱신은 남는다."""
        service, calls = recorded
        _register(fake_device_ledger, HUB_MAC, "HUB")

        with pytest.raises(ValueError):
            service.upsert_hub_and_node(HUB_MAC, NODE_MAC, "TOASTER", now=_NOW)

        assert calls == [("ledger", "find"), ("hub", "announce")]
        assert fake_repo.nodes == {}
