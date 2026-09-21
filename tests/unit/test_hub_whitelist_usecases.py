"""G2~G5 유즈케이스 단위 테스트 — 배치·되돌리기·동기화·조회.

`PlaceNodeOnHubUsecase`·`UnplaceNodeFromHubUsecase`·`SyncHubWhitelistUsecase`·
`GetHubWhitelistUsecase`(허브 화이트리스트 설계 §7). 라우터·DB 없이 가짜 저장소로 순서
(매장 경계 → 한도/원자 → 발행 → 감사)와 §3 D6(같은 허브 재배치도 항상 발행)·D12(발행
실패는 배치를 되돌리지 않는다)를 잰다.
"""

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.application.device.hub.get_hub_whitelist_usecase import GetHubWhitelistUsecase
from app.core.application.device.hub.sync_hub_whitelist_usecase import SyncHubWhitelistUsecase
from app.core.application.device.hub.whitelist_publish import HubWhitelistPublishService
from app.core.application.device.node.place_node_on_hub_usecase import PlaceNodeOnHubUsecase
from app.core.application.device.node.unplace_node_from_hub_usecase import UnplaceNodeFromHubUsecase
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.services.device.hub_whitelist_service import HubWhitelistService
from app.core.domain.services.device.node_placement_service import NodePlacementService
from app.core.domain.services.device.registry_gate import RegistryGate
from app.core.ports.contracts.hub_whitelist import WhitelistReplaceMessage
from tests.conftest import (
    FakeDeviceLedgerRepository,
    FakeDeviceRepository,
    FakeHubRepository,
    FakeNodeRepository,
    make_device,
    make_hub,
    make_node,
)

_NOW = datetime(2026, 9, 21, 12, 0, 0, tzinfo=timezone.utc)
STORE_ID = uuid4()
HUB_MAC = "AA:BB:CC:DD:EE:00"
NODE_MAC = "11:22:33:44:55:01"
ADMIN = DashboardSession(member_id="admin-whitelist-test", email="admin@example.com", is_platform_admin=True)


class _FakePublisher:
    def __init__(self, *, fail: bool = False):
        self.fail = fail
        self.published: list[tuple[str, WhitelistReplaceMessage]] = []

    async def publish_hub_whitelist(self, *, hub_mac: str, message: WhitelistReplaceMessage) -> None:
        if self.fail:
            raise ConnectionError("broker down")
        self.published.append((hub_mac, message))


@pytest.fixture()
def state() -> FakeDeviceRepository:
    return FakeDeviceRepository()


@pytest.fixture()
def hub_repository(state) -> FakeHubRepository:
    return FakeHubRepository(state)


@pytest.fixture()
def node_repository(state) -> FakeNodeRepository:
    return FakeNodeRepository(state)


@pytest.fixture()
def ledger() -> FakeDeviceLedgerRepository:
    return FakeDeviceLedgerRepository()


@pytest.fixture()
def hub_whitelist_service() -> HubWhitelistService:
    return HubWhitelistService()


@pytest.fixture()
def node_placement_service(node_repository, ledger, hub_whitelist_service) -> NodePlacementService:
    return NodePlacementService(node_repository, RegistryGate(ledger), hub_whitelist_service)


@pytest.fixture()
def publisher() -> _FakePublisher:
    return _FakePublisher()


@pytest.fixture()
def publish_service(
    node_repository, hub_repository, hub_whitelist_service, publisher
) -> HubWhitelistPublishService:
    return HubWhitelistPublishService(
        node_repository, hub_repository, hub_whitelist_service, publisher, clock=lambda: _NOW
    )


@pytest.fixture()
def place_usecase(hub_repository, hub_whitelist_service, node_placement_service, publish_service):
    return PlaceNodeOnHubUsecase(
        hub_repository, hub_whitelist_service, node_placement_service, publish_service, clock=lambda: _NOW
    )


@pytest.fixture()
def unplace_usecase(hub_repository, node_placement_service, publish_service):
    return UnplaceNodeFromHubUsecase(
        hub_repository, node_placement_service, publish_service, clock=lambda: _NOW
    )


@pytest.fixture()
def sync_usecase(hub_repository, publish_service):
    return SyncHubWhitelistUsecase(hub_repository, publish_service)


@pytest.fixture()
def get_usecase(hub_repository, node_repository, hub_whitelist_service):
    return GetHubWhitelistUsecase(hub_repository, node_repository, hub_whitelist_service)


def _seeded_hub(hub_repository, *, store_id=STORE_ID, mac_address=HUB_MAC):
    hub = make_hub(store_id=store_id, mac_address=mac_address)
    hub_repository.hubs[hub.id] = hub
    hub_repository.state._hub_mac_index[mac_address] = hub.id
    return hub


def _register_node_device(ledger, mac=NODE_MAC, **overrides):
    ledger.devices[mac] = make_device(mac_address=mac, device_type="SENSOR_NODE", **overrides)


class TestPlaceNodeOnHubUsecase:
    @pytest.mark.asyncio
    async def test_places_and_publishes(self, place_usecase, hub_repository, ledger, publisher):
        hub = _seeded_hub(hub_repository)
        _register_node_device(ledger)

        result = await place_usecase.execute(
            admin=ADMIN, store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC
        )

        assert result.node.hub_id == hub.id
        assert result.node.mac_address == NODE_MAC
        assert result.whitelist.published is True
        assert len(publisher.published) == 1

    @pytest.mark.asyncio
    async def test_a_hub_outside_the_store_boundary_is_404(self, place_usecase, hub_repository, ledger):
        hub = _seeded_hub(hub_repository, store_id=uuid4())  # 다른 매장
        _register_node_device(ledger)

        with pytest.raises(AppException) as exc:
            await place_usecase.execute(admin=ADMIN, store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC)

        assert exc.value.error_code is DeviceErrorCode.HUB_NOT_FOUND

    @pytest.mark.asyncio
    async def test_the_thirteenth_node_is_rejected(
        self, place_usecase, hub_repository, node_repository, ledger
    ):
        hub = _seeded_hub(hub_repository)
        for i in range(12):
            mac = f"11:22:33:44:66:{i:02x}"
            _register_node_device(ledger, mac=mac)
            node = make_node(hub.id, mac_address=mac)
            node_repository.nodes[node.id] = node
        _register_node_device(ledger)  # 13번째 후보

        with pytest.raises(AppException) as exc:
            await place_usecase.execute(admin=ADMIN, store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC)

        assert exc.value.error_code is DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED

    @pytest.mark.asyncio
    async def test_a_node_on_another_stores_hub_is_409(
        self, place_usecase, hub_repository, node_repository, ledger
    ):
        hub_a = _seeded_hub(hub_repository, store_id=uuid4())  # 다른 매장
        hub_b = _seeded_hub(hub_repository, mac_address="AA:BB:CC:DD:EE:99")
        _register_node_device(ledger)
        existing = make_node(hub_a.id, mac_address=NODE_MAC)
        node_repository.nodes[existing.id] = existing

        with pytest.raises(AppException) as exc:
            await place_usecase.execute(admin=ADMIN, store_id=STORE_ID, hub_id=hub_b.id, mac_address=NODE_MAC)

        assert exc.value.error_code is DeviceErrorCode.NODE_PLACED_ON_OTHER_HUB

    @pytest.mark.asyncio
    async def test_a_node_on_the_same_stores_other_hub_is_moved_and_both_hubs_are_published(
        self, place_usecase, hub_repository, node_repository, ledger, publisher
    ):
        """최종 검수 결정(C) — 같은 매장이면 409 대신 옮기고, 옛 허브에도 발행한다."""
        hub_a = _seeded_hub(hub_repository)  # 같은 매장(STORE_ID)
        hub_b = _seeded_hub(hub_repository, mac_address="AA:BB:CC:DD:EE:99")
        _register_node_device(ledger)
        existing = make_node(hub_a.id, mac_address=NODE_MAC)
        node_repository.nodes[existing.id] = existing

        result = await place_usecase.execute(
            admin=ADMIN, store_id=STORE_ID, hub_id=hub_b.id, mac_address=NODE_MAC
        )

        assert result.moved_from_hub_id == hub_a.id
        assert result.node.hub_id == hub_b.id
        assert result.node.id == existing.id
        assert result.whitelist.published is True
        # 두 허브 모두에 발행했다 — 새 허브(target)와 옛 허브(hub_a) 각각 한 번씩.
        published_hub_macs = {mac for mac, _ in publisher.published}
        assert published_hub_macs == {hub_a.mac_address, hub_b.mac_address}

    @pytest.mark.asyncio
    async def test_a_retired_device_is_409(self, place_usecase, hub_repository, ledger):
        hub = _seeded_hub(hub_repository)
        _register_node_device(ledger, retired_at=_NOW)

        with pytest.raises(AppException) as exc:
            await place_usecase.execute(admin=ADMIN, store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC)

        assert exc.value.error_code is DeviceErrorCode.DEVICE_RETIRED

    @pytest.mark.asyncio
    async def test_placing_the_same_node_on_the_same_hub_again_still_publishes(
        self, place_usecase, hub_repository, ledger, publisher
    ):
        """§3 D6 — 같은 허브 재배치는 멱등(행 안 바뀜)이어도 항상 발행한다."""
        hub = _seeded_hub(hub_repository)
        _register_node_device(ledger)
        first = await place_usecase.execute(
            admin=ADMIN, store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC
        )

        second = await place_usecase.execute(
            admin=ADMIN, store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC
        )

        assert second.node.id == first.node.id  # 멱등 — 같은 행
        assert len(publisher.published) == 2  # 그래도 두 번 다 발행했다
        assert second.whitelist.published is True

    @pytest.mark.asyncio
    async def test_publish_failure_does_not_undo_the_placement(
        self, hub_repository, ledger, node_repository, hub_whitelist_service, node_placement_service
    ):
        """§3 D12 — 발행 실패(브로커 다운)는 200 · published=false 이고 배치는 커밋된 채 남는다."""
        hub = _seeded_hub(hub_repository)
        _register_node_device(ledger)
        failing_publisher = _FakePublisher(fail=True)
        publish_service = HubWhitelistPublishService(
            node_repository, hub_repository, hub_whitelist_service, failing_publisher, clock=lambda: _NOW
        )
        usecase = PlaceNodeOnHubUsecase(
            hub_repository, hub_whitelist_service, node_placement_service, publish_service, clock=lambda: _NOW
        )

        result = await usecase.execute(admin=ADMIN, store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC)

        assert result.whitelist.published is False
        assert node_repository.nodes  # 배치는 그대로 남았다
        stored = next(iter(node_repository.nodes.values()))
        assert stored.hub_id == hub.id

    @pytest.mark.asyncio
    async def test_capacity_shrinking_between_commit_and_publish_does_not_fail_the_request(
        self, hub_repository, ledger, node_repository, hub_whitelist_service, node_placement_service
    ):
        """codex 최종 검수 A — 커밋 뒤 한도 재검증 예외가 응답을 실패시키면 안 된다.

        커밋(원자 attach) 시점엔 한도 안이었지만, 발행 단계가 다시 읽은 최신 보고에서
        capacity 가 이미 줄어 있으면 `HUB_NODE_LIMIT_EXCEEDED` 가 새로 드러난다. 이때
        200 · `published=false` 여야 한다 — 노드 행은 이미 커밋됐으니 되돌릴 것이 없다.
        `_ShrinkingCapacityHubRepository` 로 "attach 가 쓴 한도"와 "발행이 다시 읽는
        한도"를 다른 값으로 갈라 그 경합을 흉내낸다.
        """
        hub = _seeded_hub(hub_repository)
        _register_node_device(ledger)
        shrinking_repo = _ShrinkingCapacityHubRepository(hub_repository, first_capacity=None, then_capacity=0)
        publish_service = HubWhitelistPublishService(
            node_repository, shrinking_repo, hub_whitelist_service, _FakePublisher(), clock=lambda: _NOW
        )
        usecase = PlaceNodeOnHubUsecase(
            shrinking_repo, hub_whitelist_service, node_placement_service, publish_service, clock=lambda: _NOW
        )

        result = await usecase.execute(admin=ADMIN, store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC)

        assert result.whitelist.published is False
        assert node_repository.nodes  # 배치는 그대로 남았다 — 발행 실패가 되돌리지 않는다


class _ShrinkingCapacityHubRepository:
    """`get_whitelist_report` 를 부를 때마다 다른 capacity 를 주는 대역.

    usecase 의 한도 읽기(1회, attach 전)와 `HubWhitelistPublishService.publish` 의 한도
    읽기(1회, 커밋 뒤)가 **다른 순간**이라는 것을 재현한다 — 그 사이 다른 트랜잭션이
    허브의 보고된 capacity 를 좁혔다고 가정한다. 그 외 메서드는 전부 실물(fake)에 위임한다.
    """

    def __init__(self, inner, *, first_capacity, then_capacity):
        self._inner = inner
        self._reports = [
            ({"capacity": first_capacity} if first_capacity is not None else None, _NOW),
            ({"capacity": then_capacity}, _NOW),
        ]
        self._calls = 0

    def get_whitelist_report(self, *, hub_id):
        report = self._reports[min(self._calls, len(self._reports) - 1)]
        self._calls += 1
        return report

    def __getattr__(self, name):
        return getattr(self._inner, name)


class TestUnplaceNodeFromHubUsecase:
    @pytest.mark.asyncio
    async def test_unplaces_and_publishes(self, unplace_usecase, hub_repository, node_repository, publisher):
        hub = _seeded_hub(hub_repository)
        node = make_node(hub.id, mac_address=NODE_MAC, last_seen_at=None)
        node_repository.nodes[node.id] = node

        result = await unplace_usecase.execute(admin=ADMIN, store_id=STORE_ID, hub_id=hub.id, node_id=node.id)

        assert result.node_id == node.id
        assert node.id not in node_repository.nodes
        assert result.whitelist.published is True

    @pytest.mark.asyncio
    async def test_unplacing_a_node_not_on_that_hub_is_404(
        self, unplace_usecase, hub_repository, node_repository
    ):
        hub = _seeded_hub(hub_repository)
        other_hub = _seeded_hub(hub_repository, mac_address="AA:BB:CC:DD:EE:88")
        node = make_node(other_hub.id, mac_address=NODE_MAC, last_seen_at=None)
        node_repository.nodes[node.id] = node

        with pytest.raises(AppException) as exc:
            await unplace_usecase.execute(admin=ADMIN, store_id=STORE_ID, hub_id=hub.id, node_id=node.id)

        assert exc.value.error_code is DeviceErrorCode.NODE_NOT_CONNECTED

    @pytest.mark.asyncio
    async def test_unplacing_an_already_reported_node_is_409(
        self, unplace_usecase, hub_repository, node_repository
    ):
        hub = _seeded_hub(hub_repository)
        node = make_node(hub.id, mac_address=NODE_MAC, last_seen_at=_NOW)  # 보고했다
        node_repository.nodes[node.id] = node

        with pytest.raises(AppException) as exc:
            await unplace_usecase.execute(admin=ADMIN, store_id=STORE_ID, hub_id=hub.id, node_id=node.id)

        assert exc.value.error_code is DeviceErrorCode.NODE_ALREADY_REPORTED
        assert node.id in node_repository.nodes  # 안 지워졌다

    @pytest.mark.asyncio
    async def test_unplacing_carries_the_unpaired_aircon_id(
        self, unplace_usecase, hub_repository, node_repository
    ):
        hub = _seeded_hub(hub_repository)
        aircon_id = uuid4()
        node = make_node(hub.id, mac_address=NODE_MAC, last_seen_at=None, aircon_id=aircon_id)
        node_repository.nodes[node.id] = node

        result = await unplace_usecase.execute(admin=ADMIN, store_id=STORE_ID, hub_id=hub.id, node_id=node.id)

        assert result.unpaired_aircon_id == aircon_id


class TestSyncHubWhitelistUsecase:
    @pytest.mark.asyncio
    async def test_sync_publishes_even_when_the_list_is_unchanged(
        self, sync_usecase, hub_repository, node_repository, publisher
    ):
        hub = _seeded_hub(hub_repository)
        node = make_node(hub.id, mac_address=NODE_MAC)
        node_repository.nodes[node.id] = node

        first = await sync_usecase.execute(admin=ADMIN, store_id=STORE_ID, hub_id=hub.id)
        second = await sync_usecase.execute(admin=ADMIN, store_id=STORE_ID, hub_id=hub.id)

        assert first.whitelist.published is True
        assert second.whitelist.published is True
        assert len(publisher.published) == 2

    @pytest.mark.asyncio
    async def test_a_hub_outside_the_store_boundary_is_404(self, sync_usecase, hub_repository):
        hub = _seeded_hub(hub_repository, store_id=uuid4())

        with pytest.raises(AppException) as exc:
            await sync_usecase.execute(admin=ADMIN, store_id=STORE_ID, hub_id=hub.id)

        assert exc.value.error_code is DeviceErrorCode.HUB_NOT_FOUND


class TestGetHubWhitelistUsecase:
    def test_no_report_yet_is_null_and_not_in_sync(self, get_usecase, hub_repository, node_repository):
        hub = _seeded_hub(hub_repository)
        node = make_node(hub.id, mac_address=NODE_MAC)
        node_repository.nodes[node.id] = node

        result = get_usecase.execute(store_id=STORE_ID, hub_id=hub.id)

        assert result.desired.addresses == (NODE_MAC.lower(),)
        assert result.desired.count == 1
        assert result.desired.limit == 12
        assert result.reported is None
        assert result.in_sync is False

    def test_a_matching_report_is_in_sync(self, get_usecase, hub_repository, node_repository):
        hub = _seeded_hub(hub_repository)
        node = make_node(hub.id, mac_address=NODE_MAC)
        node_repository.nodes[node.id] = node
        addresses = [NODE_MAC.lower()]
        hub_repository.record_whitelist_report(
            hub_id=hub.id,
            report={"phase": "applied_saved", "applied_addresses": addresses, "capacity": 12},
            observed_at=_NOW,
        )

        result = get_usecase.execute(store_id=STORE_ID, hub_id=hub.id)

        assert result.in_sync is True
        assert result.reported["phase"] == "applied_saved"
        assert result.reported["observed_at"] == _NOW

    def test_a_mismatched_report_is_not_in_sync_but_still_shown(
        self, get_usecase, hub_repository, node_repository
    ):
        hub = _seeded_hub(hub_repository)
        node = make_node(hub.id, mac_address=NODE_MAC)
        node_repository.nodes[node.id] = node
        hub_repository.record_whitelist_report(
            hub_id=hub.id,
            report={"phase": "rejected", "applied_addresses": [], "capacity": 12, "error_stage": "ble_apply"},
            observed_at=_NOW,
        )

        result = get_usecase.execute(store_id=STORE_ID, hub_id=hub.id)

        assert result.in_sync is False
        assert result.reported["phase"] == "rejected"  # 서버가 반응 안 해도 관측은 그대로 보인다

    def test_reported_capacity_narrows_the_limit(self, get_usecase, hub_repository, node_repository):
        hub = _seeded_hub(hub_repository)
        hub_repository.record_whitelist_report(hub_id=hub.id, report={"capacity": 3}, observed_at=_NOW)

        result = get_usecase.execute(store_id=STORE_ID, hub_id=hub.id)

        assert result.desired.limit == 3

    def test_a_hub_outside_the_store_boundary_is_404(self, get_usecase, hub_repository):
        hub = _seeded_hub(hub_repository, store_id=uuid4())

        with pytest.raises(AppException) as exc:
            get_usecase.execute(store_id=STORE_ID, hub_id=hub.id)

        assert exc.value.error_code is DeviceErrorCode.HUB_NOT_FOUND
