"""허브 화이트리스트 유즈케이스 단위 테스트 — 배치·되돌리기·동기화·조회.

`PlaceNodeOnHubUsecase`·`UnplaceNodeFromHubUsecase`·`SyncHubWhitelistUsecase`·
`GetHubWhitelistUsecase`. 라우터·DB 없이 가짜 저장소로 순서(매장 경계 → 한도/원자 →
발행 → 감사)와, 같은 허브 재배치도 항상 발행한다는 것·발행 실패는 배치를 되돌리지
않는다는 것을 잰다.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.application.device.hub.get_hub_whitelist_usecase import GetHubWhitelistUsecase
from app.core.application.device.hub.sync_hub_whitelist_usecase import SyncHubWhitelistUsecase
from app.core.application.device.node.place_node_on_hub_usecase import PlaceNodeOnHubUsecase
from app.core.application.device.node.unplace_node_from_hub_usecase import UnplaceNodeFromHubUsecase
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.services.device.hub_whitelist_service import HubWhitelistService
from app.core.domain.services.device.node_placement_service import NodePlacementService
from app.core.domain.services.device.registry_gate_service import RegistryGateService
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
def publisher() -> _FakePublisher:
    return _FakePublisher()


@pytest.fixture()
def hub_whitelist_service(node_repository, hub_repository, publisher) -> HubWhitelistService:
    return HubWhitelistService(node_repository, hub_repository, publisher)


@pytest.fixture()
def node_placement_service(node_repository, ledger, hub_whitelist_service) -> NodePlacementService:
    return NodePlacementService(node_repository, RegistryGateService(ledger), hub_whitelist_service)


@pytest.fixture()
def place_usecase(hub_repository, hub_whitelist_service, node_placement_service):
    return PlaceNodeOnHubUsecase(
        hub_repository, hub_whitelist_service, node_placement_service, clock=lambda: _NOW
    )


@pytest.fixture()
def unplace_usecase(hub_repository, node_placement_service, hub_whitelist_service):
    return UnplaceNodeFromHubUsecase(
        hub_repository, node_placement_service, hub_whitelist_service, clock=lambda: _NOW
    )


@pytest.fixture()
def sync_usecase(hub_repository, hub_whitelist_service):
    return SyncHubWhitelistUsecase(hub_repository, hub_whitelist_service)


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
            actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC
        )

        assert result.node.hub_id == hub.id
        assert result.node.mac_address == NODE_MAC
        assert result.whitelist.published is True
        assert len(publisher.published) == 1
        _, sent_message = publisher.published[0]
        assert sent_message.addresses == (NODE_MAC.lower(),)

    @pytest.mark.asyncio
    async def test_publish_re_reads_the_clock_after_attach(
        self, hub_repository, node_placement_service, hub_whitelist_service, ledger
    ):
        """`attach` 가 허브 락을 기다리는 동안 시각이 밀렸을 수 있어 발행 직전에 다시 잰다.

        가짜 시계가 부를 때마다 1초씩 늘어난다. `now` 를 한 번만 읽어 재사용하면
        발행 revision 이 `attach` 호출(첫 번째) 때의 값과 같다 — 다시 읽으면 더 크다.
        """
        hub = _seeded_hub(hub_repository)
        _register_node_device(ledger)

        class _IncrementingClock:
            def __init__(self):
                self.calls = 0

            def __call__(self):
                self.calls += 1
                return _NOW + timedelta(seconds=self.calls)

        clock = _IncrementingClock()
        usecase = PlaceNodeOnHubUsecase(
            hub_repository, hub_whitelist_service, node_placement_service, clock=clock
        )

        result = await usecase.execute(
            actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC
        )

        # attach 용으로 한 번, 발행 직전 재-읽기로 한 번 — 최소 두 번은 불려야 한다.
        assert clock.calls >= 2
        attach_time_revision = int((_NOW + timedelta(seconds=1)).timestamp())
        assert result.whitelist.revision > attach_time_revision

    @pytest.mark.asyncio
    async def test_a_hub_outside_the_store_boundary_is_404(self, place_usecase, hub_repository, ledger):
        hub = _seeded_hub(hub_repository, store_id=uuid4())  # 다른 매장
        _register_node_device(ledger)

        with pytest.raises(AppException) as exc:
            await place_usecase.execute(
                actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC
            )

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
            await place_usecase.execute(
                actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC
            )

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
            await place_usecase.execute(
                actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub_b.id, mac_address=NODE_MAC
            )

        assert exc.value.error_code is DeviceErrorCode.NODE_PLACED_ON_OTHER_HUB

    @pytest.mark.asyncio
    async def test_a_node_on_the_same_stores_other_hub_is_moved_and_both_hubs_are_published(
        self, place_usecase, hub_repository, node_repository, ledger, publisher
    ):
        """같은 매장이면 409 대신 옮기고, 옛 허브에도 발행한다."""
        hub_a = _seeded_hub(hub_repository)  # 같은 매장(STORE_ID)
        hub_b = _seeded_hub(hub_repository, mac_address="AA:BB:CC:DD:EE:99")
        _register_node_device(ledger)
        existing = make_node(hub_a.id, mac_address=NODE_MAC)
        node_repository.nodes[existing.id] = existing

        result = await place_usecase.execute(
            actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub_b.id, mac_address=NODE_MAC
        )

        assert result.moved_from_hub_id == hub_a.id
        assert result.node.hub_id == hub_b.id
        assert result.node.id == existing.id
        assert result.whitelist.published is True
        # 두 허브 모두에 발행했다 — 새 허브(target)와 옛 허브(hub_a) 각각 한 번씩.
        published_hub_macs = {mac for mac, _ in publisher.published}
        assert published_hub_macs == {hub_a.mac_address, hub_b.mac_address}
        # 옮긴 노드는 새 허브(hub_b) 발행 목록엔 있고 옛 허브(hub_a) 발행 목록엔 없다.
        published_by_hub = {mac: message.addresses for mac, message in publisher.published}
        assert NODE_MAC.lower() in published_by_hub[hub_b.mac_address]
        assert NODE_MAC.lower() not in published_by_hub[hub_a.mac_address]
        # 이동이면 응답에 옛 허브의 발행 접수증도 실린다.
        assert result.moved_from_whitelist is not None
        assert result.moved_from_whitelist.published is True

    @pytest.mark.asyncio
    async def test_a_node_on_an_unassigned_hub_is_moved_and_both_hubs_are_published(
        self, place_usecase, hub_repository, node_repository, ledger, publisher
    ):
        """매장에서 뗀 허브(store_id IS NULL)의 노드도 옮긴다.

        옛 허브를 다시 찾아 발행하는 자리(`hub_repository.find(store_id=..., hub_id=...)`)가
        대상 매장(`STORE_ID`)으로 걸러 조회하면, 매장이 없는 옛 허브는 그 필터에 안 걸려
        `None` 이 되고 발행이 조용히 건너뛰어진다 — 그래서 그 재조회는 매장 경계 없이
        (`ANY_STORE`) 이뤄져야 한다.
        """
        hub_a = _seeded_hub(hub_repository, store_id=None)  # 매장에서 뗀 허브
        hub_b = _seeded_hub(hub_repository, mac_address="AA:BB:CC:DD:EE:99")
        _register_node_device(ledger)
        existing = make_node(hub_a.id, mac_address=NODE_MAC)
        node_repository.nodes[existing.id] = existing

        result = await place_usecase.execute(
            actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub_b.id, mac_address=NODE_MAC
        )

        assert result.moved_from_hub_id == hub_a.id
        assert result.node.hub_id == hub_b.id
        published_hub_macs = {mac for mac, _ in publisher.published}
        assert published_hub_macs == {hub_a.mac_address, hub_b.mac_address}
        assert result.moved_from_whitelist is not None
        assert result.moved_from_whitelist.published is True

    @pytest.mark.asyncio
    async def test_old_hub_publish_failure_is_visible_via_moved_from_whitelist(
        self, hub_repository, node_repository, ledger, node_placement_service
    ):
        """새 허브 성공 + 옛 허브 실패가 응답에서 안 사라진다."""
        hub_a = _seeded_hub(hub_repository)
        hub_b = _seeded_hub(hub_repository, mac_address="AA:BB:CC:DD:EE:99")
        _register_node_device(ledger)
        existing = make_node(hub_a.id, mac_address=NODE_MAC)
        node_repository.nodes[existing.id] = existing
        publisher = _SelectiveFailurePublisher(fail_for={hub_a.mac_address})
        service = HubWhitelistService(node_repository, hub_repository, publisher)
        usecase = PlaceNodeOnHubUsecase(hub_repository, service, node_placement_service, clock=lambda: _NOW)

        result = await usecase.execute(
            actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub_b.id, mac_address=NODE_MAC
        )

        assert result.whitelist.published is True  # 새 허브는 성공
        assert result.moved_from_whitelist is not None
        assert result.moved_from_whitelist.published is False  # 옛 허브는 실패 — 안 숨는다

    @pytest.mark.asyncio
    async def test_new_hub_publish_failure_is_visible_while_old_hub_still_succeeds(
        self, hub_repository, node_repository, ledger, node_placement_service
    ):
        hub_a = _seeded_hub(hub_repository)
        hub_b = _seeded_hub(hub_repository, mac_address="AA:BB:CC:DD:EE:99")
        _register_node_device(ledger)
        existing = make_node(hub_a.id, mac_address=NODE_MAC)
        node_repository.nodes[existing.id] = existing
        publisher = _SelectiveFailurePublisher(fail_for={hub_b.mac_address})
        service = HubWhitelistService(node_repository, hub_repository, publisher)
        usecase = PlaceNodeOnHubUsecase(hub_repository, service, node_placement_service, clock=lambda: _NOW)

        result = await usecase.execute(
            actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub_b.id, mac_address=NODE_MAC
        )

        assert result.whitelist.published is False  # 새 허브가 실패
        assert result.moved_from_whitelist is not None
        assert result.moved_from_whitelist.published is True  # 옛 허브는 성공 — 안 가려진다

    @pytest.mark.asyncio
    async def test_old_hub_limit_exceeded_after_commit_is_visible_via_moved_from_whitelist(
        self, hub_repository, node_repository, ledger, node_placement_service
    ):
        """옛 허브 쪽에서 커밋 뒤 처음 드러난 한도 초과도 예외로 안 새고 결과에 보인다.

        이동으로 노드가 빠져도 옛 허브에 남은 노드가 더 있으면 그 목록이 여전히 옛
        허브의(보고된) capacity 를 넘을 수 있다 — `after_commit=True` 라 409 로 새지
        않고 `published=false` 로 접혀야 하며, 그 값이 `moved_from_whitelist` 로
        드러나야 한다(그냥 삼켜서 안 보이면 회귀가 재현된다).
        """
        hub_a = _seeded_hub(hub_repository)
        hub_b = _seeded_hub(hub_repository, mac_address="AA:BB:CC:DD:EE:99")
        _register_node_device(ledger)
        moving = make_node(hub_a.id, mac_address=NODE_MAC)
        node_repository.nodes[moving.id] = moving
        staying = make_node(hub_a.id, mac_address="11:22:33:44:55:02")
        node_repository.nodes[staying.id] = staying
        capacity_zero_for_hub_a = _CapacityZeroForOneHub(hub_repository, zero_capacity_hub_id=hub_a.id)
        service = HubWhitelistService(node_repository, capacity_zero_for_hub_a, _FakePublisher())
        usecase = PlaceNodeOnHubUsecase(
            capacity_zero_for_hub_a, service, node_placement_service, clock=lambda: _NOW
        )

        result = await usecase.execute(
            actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub_b.id, mac_address=NODE_MAC
        )

        assert result.whitelist.published is True  # 새 허브(hub_b)는 capacity 제한이 없다
        assert result.moved_from_whitelist is not None
        assert result.moved_from_whitelist.published is False  # 옛 허브는 한도 초과로 못 보냈다

    @pytest.mark.asyncio
    async def test_moving_from_a_hub_the_repository_cannot_find_skips_publish_without_raising(
        self, place_usecase, hub_repository, node_repository, ledger, publisher
    ):
        """옛 허브를 재조회에서 못 찾아도(사라졌거나 경계 밖) 예외로 안 새고 접힌다."""
        hub_b = _seeded_hub(hub_repository, mac_address="AA:BB:CC:DD:EE:99")
        vanished_hub_id = uuid4()  # hub_repository 에 없는 허브
        _register_node_device(ledger)
        existing = make_node(vanished_hub_id, mac_address=NODE_MAC)
        node_repository.nodes[existing.id] = existing

        result = await place_usecase.execute(
            actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub_b.id, mac_address=NODE_MAC
        )

        assert result.moved_from_hub_id == vanished_hub_id
        assert result.whitelist.published is True  # 새 허브는 정상 발행
        assert result.moved_from_whitelist is not None
        assert result.moved_from_whitelist.published is False  # 옛 허브는 발행 시도조차 못 함

    @pytest.mark.asyncio
    async def test_a_retired_device_is_409(self, place_usecase, hub_repository, ledger):
        hub = _seeded_hub(hub_repository)
        _register_node_device(ledger, retired_at=_NOW)

        with pytest.raises(AppException) as exc:
            await place_usecase.execute(
                actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC
            )

        assert exc.value.error_code is DeviceErrorCode.DEVICE_RETIRED

    @pytest.mark.asyncio
    async def test_placing_the_same_node_on_the_same_hub_again_still_publishes(
        self, place_usecase, hub_repository, ledger, publisher
    ):
        """같은 허브 재배치는 멱등(행 안 바뀜)이어도 항상 발행한다."""
        hub = _seeded_hub(hub_repository)
        _register_node_device(ledger)
        first = await place_usecase.execute(
            actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC
        )

        second = await place_usecase.execute(
            actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC
        )

        assert second.node.id == first.node.id  # 멱등 — 같은 행
        assert len(publisher.published) == 2  # 그래도 두 번 다 발행했다
        assert second.whitelist.published is True

    @pytest.mark.asyncio
    async def test_publish_failure_does_not_undo_the_placement(
        self, hub_repository, ledger, node_repository, node_placement_service
    ):
        """발행 실패(브로커 다운)는 200 · published=false 이고 배치는 커밋된 채 남는다."""
        hub = _seeded_hub(hub_repository)
        _register_node_device(ledger)
        failing_publisher = _FakePublisher(fail=True)
        service = HubWhitelistService(node_repository, hub_repository, failing_publisher)
        usecase = PlaceNodeOnHubUsecase(hub_repository, service, node_placement_service, clock=lambda: _NOW)

        result = await usecase.execute(
            actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC
        )

        assert result.whitelist.published is False
        assert node_repository.nodes  # 배치는 그대로 남았다
        stored = next(iter(node_repository.nodes.values()))
        assert stored.hub_id == hub.id

    @pytest.mark.asyncio
    async def test_capacity_shrinking_between_commit_and_publish_does_not_fail_the_request(
        self, hub_repository, ledger, node_repository, node_placement_service
    ):
        """커밋 뒤 한도 재검증 예외가 응답을 실패시키면 안 된다.

        커밋(원자 attach) 시점엔 한도 안이었지만, 발행 단계가 다시 읽은 최신 보고에서
        capacity 가 이미 줄어 있으면 `HUB_NODE_LIMIT_EXCEEDED` 가 새로 드러난다. 이때
        200 · `published=false` 여야 한다 — 노드 행은 이미 커밋됐으니 되돌릴 것이 없다.
        `_ShrinkingCapacityHubRepository` 로 "attach 가 쓴 한도"와 "발행이 다시 읽는
        한도"를 다른 값으로 갈라 그 경합을 흉내낸다.
        """
        hub = _seeded_hub(hub_repository)
        _register_node_device(ledger)
        shrinking_repo = _ShrinkingCapacityHubRepository(hub_repository, first_capacity=None, then_capacity=0)
        service = HubWhitelistService(node_repository, shrinking_repo, _FakePublisher())
        usecase = PlaceNodeOnHubUsecase(shrinking_repo, service, node_placement_service, clock=lambda: _NOW)

        result = await usecase.execute(
            actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub.id, mac_address=NODE_MAC
        )

        assert result.whitelist.published is False
        assert node_repository.nodes  # 배치는 그대로 남았다 — 발행 실패가 되돌리지 않는다


class _SelectiveFailurePublisher:
    """지정한 허브 MAC 으로의 발행만 브로커 장애처럼 실패시킨다.

    이동 시 새 허브·옛 허브 발행이 서로 독립적으로 성공/실패할 수 있다는 것을
    재현한다. `_FakePublisher(fail=True)` 는 전부 아니면 전무라 이 갈래를 못 잰다.
    """

    def __init__(self, *, fail_for: set[str]):
        self.fail_for = fail_for
        self.published: list[tuple[str, WhitelistReplaceMessage]] = []

    async def publish_hub_whitelist(self, *, hub_mac: str, message: WhitelistReplaceMessage) -> None:
        if hub_mac in self.fail_for:
            raise ConnectionError("broker down")
        self.published.append((hub_mac, message))


class _CapacityZeroForOneHub:
    """지정한 허브 하나만 capacity=0 을 보고한 것처럼 군다 — 그 허브만 한도를 넘긴다.

    `_ShrinkingCapacityHubRepository` 는 "호출 순번"으로 갈랐는데, 이동에서는 새
    허브·옛 허브 둘 다 발행하므로 순번이 아니라 **어느 허브인지**로 갈라야 한다.
    """

    def __init__(self, inner, *, zero_capacity_hub_id):
        self._inner = inner
        self._zero_capacity_hub_id = zero_capacity_hub_id

    def get_whitelist_report(self, *, hub_id):
        if hub_id == self._zero_capacity_hub_id:
            return ({"capacity": 0}, _NOW)
        return self._inner.get_whitelist_report(hub_id=hub_id)

    def __getattr__(self, name):
        return getattr(self._inner, name)


class _ShrinkingCapacityHubRepository:
    """`get_whitelist_report` 를 부를 때마다 다른 capacity 를 주는 대역.

    usecase 의 한도 읽기(1회, attach 전)와 `HubWhitelistService.publish` 의 한도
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

        result = await unplace_usecase.execute(
            actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub.id, node_id=node.id
        )

        assert result.node_id == node.id
        assert node_repository.nodes[node.id].hub_id is None
        assert result.whitelist.published is True
        _, sent_message = publisher.published[0]
        assert NODE_MAC.lower() not in sent_message.addresses

    @pytest.mark.asyncio
    async def test_unplacing_a_node_not_on_that_hub_is_404(
        self, unplace_usecase, hub_repository, node_repository
    ):
        hub = _seeded_hub(hub_repository)
        other_hub = _seeded_hub(hub_repository, mac_address="AA:BB:CC:DD:EE:88")
        node = make_node(other_hub.id, mac_address=NODE_MAC, last_seen_at=None)
        node_repository.nodes[node.id] = node

        with pytest.raises(AppException) as exc:
            await unplace_usecase.execute(
                actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub.id, node_id=node.id
            )

        assert exc.value.error_code is DeviceErrorCode.NODE_NOT_CONNECTED

    @pytest.mark.asyncio
    async def test_unplacing_a_reported_node_also_succeeds(
        self, unplace_usecase, hub_repository, node_repository
    ):
        hub = _seeded_hub(hub_repository)
        node = make_node(hub.id, mac_address=NODE_MAC, last_seen_at=_NOW)  # 보고했다
        node_repository.nodes[node.id] = node

        result = await unplace_usecase.execute(
            actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub.id, node_id=node.id
        )

        assert result.node_id == node.id
        assert node_repository.nodes[node.id].hub_id is None  # 행은 남고 소속만 빠진다
        assert node_repository.nodes[node.id].last_seen_at == _NOW  # 이력은 그대로다

    @pytest.mark.asyncio
    async def test_unplacing_carries_the_unpaired_aircon_id(
        self, unplace_usecase, hub_repository, node_repository
    ):
        hub = _seeded_hub(hub_repository)
        aircon_id = uuid4()
        node = make_node(hub.id, mac_address=NODE_MAC, last_seen_at=None, aircon_id=aircon_id)
        node_repository.nodes[node.id] = node

        result = await unplace_usecase.execute(
            actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub.id, node_id=node.id
        )

        assert result.unpaired_aircon_id == aircon_id

    @pytest.mark.asyncio
    async def test_capacity_exceeded_after_commit_does_not_fail_the_request(
        self, unplace_usecase, hub_repository, node_repository
    ):
        """`place` 쪽과 같은 경합이 되돌리기(unplace) 경로에도 있다.

        되돌리기는 목록을 줄이기만 하지만, 남은 멤버 수가 그 사이 좁아진 capacity 를
        이미 넘고 있을 수 있다(예: 허브가 그 사이 더 작은 capacity 를 새로 보고했다) —
        이때도 되돌리기는 이미 커밋됐으므로 예외로 새면 안 되고 `published=false` 로
        접혀야 한다. `place` 쪽 형제 테스트
        (`test_capacity_shrinking_between_commit_and_publish_does_not_fail_the_request`)
        와 같은 계약을 되돌리기 쪽에도 명시적으로 건다.
        """
        hub = _seeded_hub(hub_repository)
        node = make_node(hub.id, mac_address=NODE_MAC, last_seen_at=None)
        node_repository.nodes[node.id] = node
        staying = make_node(hub.id, mac_address="11:22:33:44:55:03", last_seen_at=_NOW)
        node_repository.nodes[staying.id] = staying
        hub_repository.record_whitelist_report(hub_id=hub.id, report={"capacity": 0}, observed_at=_NOW)

        result = await unplace_usecase.execute(
            actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub.id, node_id=node.id
        )

        assert result.whitelist.published is False  # 남은 1명이 capacity(0)를 넘는다
        assert node_repository.nodes[node.id].hub_id is None  # 되돌리기 자체는 그대로 커밋됐다


class TestSyncHubWhitelistUsecase:
    @pytest.mark.asyncio
    async def test_sync_publishes_even_when_the_list_is_unchanged(
        self, sync_usecase, hub_repository, node_repository, publisher
    ):
        hub = _seeded_hub(hub_repository)
        node = make_node(hub.id, mac_address=NODE_MAC)
        node_repository.nodes[node.id] = node

        first = await sync_usecase.execute(actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub.id)
        second = await sync_usecase.execute(actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub.id)

        assert first.whitelist.published is True
        assert second.whitelist.published is True
        assert len(publisher.published) == 2

    @pytest.mark.asyncio
    async def test_a_hub_outside_the_store_boundary_is_404(self, sync_usecase, hub_repository):
        hub = _seeded_hub(hub_repository, store_id=uuid4())

        with pytest.raises(AppException) as exc:
            await sync_usecase.execute(actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub.id)

        assert exc.value.error_code is DeviceErrorCode.HUB_NOT_FOUND


def _audit_records(caplog, event: str) -> list:
    return [r for r in caplog.records if getattr(r, "_obs", {}).get("event") == event]


class TestHubWhitelistAudit:
    """배치·되돌리기·동기화 세 감사가 공통 발행 필드와 각자의 고유 필드를 싣는지 잰다."""

    @pytest.mark.asyncio
    async def test_place_unplace_sync_audits_carry_the_expected_payload(
        self,
        place_usecase,
        unplace_usecase,
        sync_usecase,
        hub_repository,
        node_repository,
        ledger,
        caplog,
    ):
        hub_a = _seeded_hub(hub_repository)
        hub_b = _seeded_hub(hub_repository, mac_address="AA:BB:CC:DD:EE:99")
        _register_node_device(ledger)

        with caplog.at_level("INFO"):
            place_result = await place_usecase.execute(
                actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub_a.id, mac_address=NODE_MAC
            )
        place_records = _audit_records(caplog, "node_placed_on_hub")
        assert len(place_records) == 1
        place_payload = place_records[0]._obs["payload"]
        assert place_payload["member_id"] == ADMIN.member_id
        assert place_payload["store_id"] == str(STORE_ID)
        assert place_payload["hub_mac"] == hub_a.mac_address
        assert place_payload["revision"] == place_result.whitelist.revision
        assert place_payload["published"] == place_result.whitelist.published
        assert place_payload["moved_from_hub_id"] is None  # 신규 배치라 이동이 아니다

        caplog.clear()
        # 같은 매장의 다른 허브로 옮긴다 — moved_from_* 를 잰다.
        with caplog.at_level("INFO"):
            move_result = await place_usecase.execute(
                actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub_b.id, mac_address=NODE_MAC
            )
        move_records = _audit_records(caplog, "node_placed_on_hub")
        assert len(move_records) == 1
        move_payload = move_records[0]._obs["payload"]
        assert move_payload["moved_from_hub_id"] == str(hub_a.id)
        assert move_payload["moved_from_hub_mac"] == hub_a.mac_address
        assert move_payload["moved_from_revision"] == move_result.moved_from_whitelist.revision
        assert move_payload["moved_from_published"] == move_result.moved_from_whitelist.published

        caplog.clear()
        with caplog.at_level("INFO"):
            unplace_result = await unplace_usecase.execute(
                actor_member_id=ADMIN.member_id,
                store_id=STORE_ID,
                hub_id=hub_b.id,
                node_id=move_result.node.id,
            )
        unplace_records = _audit_records(caplog, "node_unplaced_from_hub")
        assert len(unplace_records) == 1
        unplace_payload = unplace_records[0]._obs["payload"]
        assert unplace_payload["member_id"] == ADMIN.member_id
        assert unplace_payload["store_id"] == str(STORE_ID)
        assert unplace_payload["hub_mac"] == hub_b.mac_address
        assert unplace_payload["revision"] == unplace_result.whitelist.revision
        assert unplace_payload["published"] == unplace_result.whitelist.published
        assert unplace_payload["mac_address"] == NODE_MAC

        caplog.clear()
        with caplog.at_level("INFO"):
            sync_result = await sync_usecase.execute(
                actor_member_id=ADMIN.member_id, store_id=STORE_ID, hub_id=hub_b.id
            )
        sync_records = _audit_records(caplog, "hub_whitelist_sync_requested")
        assert len(sync_records) == 1
        sync_payload = sync_records[0]._obs["payload"]
        assert sync_payload["member_id"] == ADMIN.member_id
        assert sync_payload["store_id"] == str(STORE_ID)
        assert sync_payload["hub_mac"] == hub_b.mac_address
        assert sync_payload["revision"] == sync_result.whitelist.revision
        assert sync_payload["published"] == sync_result.whitelist.published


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
