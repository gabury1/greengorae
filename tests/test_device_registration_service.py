from uuid import uuid4

from app.core.domain.services.device.device_registration_service import DeviceRegistrationService
from tests.conftest import make_hub

from datetime import datetime, timezone

_NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


class TestDeviceRegistrationService:
    def test_upsert_hub_new(
        self,
        device_registration_service: DeviceRegistrationService,
        fake_repo,
    ):
        """새 MAC 주소의 허브는 생성되며 name=MAC, firmware='unknown', store_id=None."""
        result = device_registration_service.upsert_hub("AA:BB:CC:DD:EE:00", now=_NOW)

        assert result.mac_address == "AA:BB:CC:DD:EE:00"
        assert result.name == "AA:BB:CC:DD:EE:00"
        assert result.firmware_version == "unknown"
        assert result.store_id is None
        # fake_repo에도 저장되어 있어야 함
        assert len(fake_repo.hubs) == 1

    def test_upsert_hub_existing(
        self,
        device_registration_service: DeviceRegistrationService,
        fake_repo,
    ):
        """이미 존재하는 MAC의 허브는 store_id와 name이 변경되지 않고 last_seen_at만 갱신된다."""
        store_id = uuid4()
        hub = make_hub(store_id=store_id, mac_address="AA:BB:CC:DD:EE:00", name="커스텀 이름")
        fake_repo.hubs[hub.id] = hub
        fake_repo._hub_mac_index[hub.mac_address] = hub.id
        original_last_seen = hub.last_seen_at

        result = device_registration_service.upsert_hub("AA:BB:CC:DD:EE:00", now=_NOW)

        assert result.store_id == store_id
        assert result.name == "커스텀 이름"
        assert result.last_seen_at is not None
        assert result.last_seen_at >= original_last_seen

    def test_upsert_node_new(
        self,
        device_registration_service: DeviceRegistrationService,
        fake_repo,
    ):
        """새 노드 MAC이면 생성되며 hub_id가 매칭되고 aircon_id=None, firmware='unknown'."""
        hub = make_hub(mac_address="HH:HH:HH:HH:HH:HH")
        fake_repo.hubs[hub.id] = hub
        fake_repo._hub_mac_index[hub.mac_address] = hub.id

        result = device_registration_service.upsert_node(
            "HH:HH:HH:HH:HH:HH",
            "NN:NN:NN:NN:NN:NN",
            "SENSOR_NODE",
            now=_NOW,
        )

        assert result.hub_id == hub.id
        assert result.mac_address == "NN:NN:NN:NN:NN:NN"
        assert result.node_type == "SENSOR_NODE"
        assert result.aircon_id is None
        assert result.firmware_version == "unknown"
        assert len(fake_repo.nodes) == 1

    def test_upsert_node_existing(
        self,
        device_registration_service: DeviceRegistrationService,
        fake_repo,
    ):
        """이미 존재하는 노드 MAC이면 aircon_id가 유지되고 last_seen_at만 갱신된다."""
        hub = make_hub(mac_address="HH:HH:HH:HH:HH:HH")
        fake_repo.hubs[hub.id] = hub
        fake_repo._hub_mac_index[hub.mac_address] = hub.id

        aircon_id = uuid4()
        # 기존 노드를 직접 넣기
        from tests.conftest import make_node

        node = make_node(
            hub_id=hub.id,
            aircon_id=aircon_id,
            mac_address="NN:NN:NN:NN:NN:NN",
            node_type="SENSOR_NODE",
        )
        fake_repo.nodes[node.id] = node
        original_last_seen = node.last_seen_at

        result = device_registration_service.upsert_node(
            "HH:HH:HH:HH:HH:HH",
            "NN:NN:NN:NN:NN:NN",
            "SENSOR_NODE",
            now=_NOW,
        )

        assert result.aircon_id == aircon_id
        assert result.last_seen_at >= original_last_seen
