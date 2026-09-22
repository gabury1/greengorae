"""`HubWhitelistService.publish` 단위 테스트.

목록 계산 → 한도 → 메시지 조립 → 발행. 발행 실패(브로커)는 삼키고 `published=False`,
메시지 조립 실패(`HUB_NODE_LIMIT_EXCEEDED`)는 삼키지 않는다.
"""

from datetime import datetime, timezone

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.values.hub_whitelist_publication import HubWhitelistPublication
from app.core.domain.services.device.hub_whitelist_service import HubWhitelistService
from app.core.ports.contracts.hub_whitelist import UINT32_MAX, HubWhitelistCommand
from tests.conftest import FakeDeviceRepository, FakeHubRepository, FakeNodeRepository, make_hub, make_node

_NOW = datetime(2026, 9, 21, 12, 0, 0, tzinfo=timezone.utc)
HUB_MAC = "AA:BB:CC:DD:EE:00"


class _FakePublisher:
    """`HubWhitelistPublisher` 포트의 대역 — 성공/실패를 스위치 하나로 흉내낸다."""

    def __init__(self, *, fail: bool = False):
        self.fail = fail
        self.published: list[tuple[str, HubWhitelistCommand]] = []

    async def publish_hub_whitelist(self, *, hub_mac: str, command: HubWhitelistCommand) -> None:
        if self.fail:
            raise ConnectionError("broker down")
        self.published.append((hub_mac, command))


@pytest.fixture()
def state() -> FakeDeviceRepository:
    return FakeDeviceRepository()


@pytest.fixture()
def node_repository(state) -> FakeNodeRepository:
    return FakeNodeRepository(state)


@pytest.fixture()
def hub_repository(state) -> FakeHubRepository:
    return FakeHubRepository(state)


def _service(node_repository, hub_repository, publisher) -> HubWhitelistService:
    return HubWhitelistService(node_repository, hub_repository, publisher)


class TestPublishHappyPath:
    @pytest.mark.asyncio
    async def test_publishes_the_computed_list(self, state, node_repository, hub_repository):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        node = make_node(hub.id, mac_address="11:22:33:44:55:01")
        state.nodes[node.id] = node
        publisher = _FakePublisher()
        service = _service(node_repository, hub_repository, publisher)

        result = await service.publish(hub=hub, now=_NOW)

        assert result.published is True
        assert result.revision == result.request_id == int(_NOW.timestamp())
        assert len(publisher.published) == 1
        sent_mac, sent_message = publisher.published[0]
        assert sent_mac == HUB_MAC
        assert sent_message.addresses == ("11:22:33:44:55:01".lower(),)

    @pytest.mark.asyncio
    async def test_retired_members_are_excluded(self, state, node_repository, hub_repository):
        """폐기 제외는 `HubWhitelistService.addresses_of` 가 진다 — 이 서비스는 판정하지 않는다."""
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        alive = make_node(hub.id, mac_address="11:22:33:44:55:01")
        retired = make_node(hub.id, mac_address="11:22:33:44:55:02")
        state.nodes[alive.id] = alive
        state.nodes[retired.id] = retired
        state.retired_node_macs.add(retired.mac_address)
        publisher = _FakePublisher()
        service = _service(node_repository, hub_repository, publisher)

        await service.publish(hub=hub, now=_NOW)

        _, sent_message = publisher.published[0]
        assert sent_message.addresses == ("11:22:33:44:55:01".lower(),)

    @pytest.mark.asyncio
    async def test_a_hub_with_no_members_publishes_an_empty_list(
        self, state, node_repository, hub_repository
    ):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        publisher = _FakePublisher()
        service = _service(node_repository, hub_repository, publisher)

        result = await service.publish(hub=hub, now=_NOW)

        assert result.published is True
        _, sent_message = publisher.published[0]
        assert sent_message.addresses == ()


class TestCapacityFromTheLastReport:
    @pytest.mark.asyncio
    async def test_no_report_uses_the_hard_limit_of_twelve(self, state, node_repository, hub_repository):
        """보고가 없으면 한도가 12다 — 12개는 통과, 13개째는 다음 테스트가 잰다."""
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        for i in range(12):
            node = make_node(hub.id, mac_address=f"11:22:33:44:66:{i:02x}")
            state.nodes[node.id] = node
        publisher = _FakePublisher()
        service = _service(node_repository, hub_repository, publisher)

        result = await service.publish(hub=hub, now=_NOW)

        assert result.published is True
        assert len(publisher.published[0][1].addresses) == 12

    @pytest.mark.asyncio
    async def test_a_reported_capacity_narrows_the_limit_and_over_limit_raises(
        self, state, node_repository, hub_repository
    ):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        hub_repository.record_whitelist_report(hub_id=hub.id, report={"capacity": 1}, observed_at=_NOW)
        node1 = make_node(hub.id, mac_address="11:22:33:44:77:01")
        node2 = make_node(hub.id, mac_address="11:22:33:44:77:02")
        state.nodes[node1.id] = node1
        state.nodes[node2.id] = node2
        publisher = _FakePublisher()
        service = _service(node_repository, hub_repository, publisher)

        with pytest.raises(AppException) as exc:
            await service.publish(hub=hub, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED
        assert publisher.published == [], "조립 실패는 발행 시도 자체를 안 한다"


class TestAfterCommitSwallowsOnlyTheLimitExceededException:
    """커밋 뒤 호출(배치·해제)에서 한도 초과는 예외가 아니라 published=false."""

    @pytest.mark.asyncio
    async def test_after_commit_true_returns_published_false_instead_of_raising(
        self, state, node_repository, hub_repository
    ):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        hub_repository.record_whitelist_report(hub_id=hub.id, report={"capacity": 1}, observed_at=_NOW)
        node1 = make_node(hub.id, mac_address="11:22:33:44:99:01")
        node2 = make_node(hub.id, mac_address="11:22:33:44:99:02")
        state.nodes[node1.id] = node1
        state.nodes[node2.id] = node2
        publisher = _FakePublisher()
        service = _service(node_repository, hub_repository, publisher)

        result = await service.publish(hub=hub, now=_NOW, after_commit=True)

        assert isinstance(result, HubWhitelistPublication)
        assert result.published is False
        assert result.revision == result.request_id == int(_NOW.timestamp())
        assert publisher.published == [], "조립 실패는 발행 시도 자체를 안 한다(after_commit 이어도 같다)"

    @pytest.mark.asyncio
    async def test_after_commit_true_still_raises_a_real_validation_bug(
        self, state, node_repository, hub_repository
    ):
        """`after_commit=True` 가 삼키는 것은 정확히 HUB_NODE_LIMIT_EXCEEDED 뿐이다.

        진짜 프로그램 결함(채번기가 이미 계약 상한이라 다음 발급이 그 밖으로 나가는 경우)은
        커밋 뒤여도 그대로 올라가야 한다 — 그걸 삼키면 실제 버그가 조용히 발행 실패로 위장된다.
        """
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        state.hub_whitelist_revisions[hub.id] = UINT32_MAX  # 채번기가 이미 계약 상한
        publisher = _FakePublisher()
        service = _service(node_repository, hub_repository, publisher)

        with pytest.raises(ValueError):
            await service.publish(hub=hub, now=_NOW, after_commit=True)

    @pytest.mark.asyncio
    async def test_after_commit_false_still_raises_the_limit_exceeded(
        self, state, node_repository, hub_repository
    ):
        """기본값(`after_commit=False`, 동기화 유즈케이스)은 지금처럼 그대로 409 다."""
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        hub_repository.record_whitelist_report(hub_id=hub.id, report={"capacity": 0}, observed_at=_NOW)
        node = make_node(hub.id, mac_address="11:22:33:44:99:03")
        state.nodes[node.id] = node
        publisher = _FakePublisher()
        service = _service(node_repository, hub_repository, publisher)

        with pytest.raises(AppException) as exc:
            await service.publish(hub=hub, now=_NOW)  # after_commit 기본값 False

        assert exc.value.error_code is DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED


class TestLimitOf:
    """한도 조립 — `limit_of` 하나가 보고를 읽어 `limit_for` 를 재는지."""

    def test_no_report_at_all_defaults_to_the_hard_limit(self, hub_repository):
        hub = make_hub(mac_address=HUB_MAC)
        service = _service(None, hub_repository, None)

        assert service.limit_of(hub.id) == 12

    def test_a_reported_capacity_narrows_the_limit(self, hub_repository):
        hub = make_hub(mac_address=HUB_MAC)
        hub_repository.record_whitelist_report(hub_id=hub.id, report={"capacity": 5}, observed_at=_NOW)
        service = _service(None, hub_repository, None)

        assert service.limit_of(hub.id) == 5


class TestBrokerFailureIsSwallowedButValidationIsNot:
    @pytest.mark.asyncio
    async def test_broker_failure_returns_published_false(self, state, node_repository, hub_repository):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        publisher = _FakePublisher(fail=True)
        service = _service(node_repository, hub_repository, publisher)

        result = await service.publish(hub=hub, now=_NOW)

        assert isinstance(result, HubWhitelistPublication)
        assert result.published is False
        assert result.revision == result.request_id == int(_NOW.timestamp())

    @pytest.mark.asyncio
    async def test_validation_failure_is_not_swallowed_even_if_the_broker_would_have_failed_too(
        self, state, node_repository, hub_repository
    ):
        """검증 실패가 브로커 예외와 같은 `except Exception` 에 안 걸린다는 것을 함께 잰다."""
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        hub_repository.record_whitelist_report(hub_id=hub.id, report={"capacity": 0}, observed_at=_NOW)
        node = make_node(hub.id, mac_address="11:22:33:44:88:01")
        state.nodes[node.id] = node
        publisher = _FakePublisher(fail=True)
        service = _service(node_repository, hub_repository, publisher)

        with pytest.raises(AppException) as exc:
            await service.publish(hub=hub, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED


class TestRevisionIsPerHubMonotonic:
    """`revision` 은 `now` 가 아니라 허브별 채번기가 정한다 — 같은 초 두 번도 갈린다."""

    @pytest.mark.asyncio
    async def test_publishing_twice_in_the_same_second_increments_the_revision(
        self, state, node_repository, hub_repository
    ):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        publisher = _FakePublisher()
        service = _service(node_repository, hub_repository, publisher)

        first = await service.publish(hub=hub, now=_NOW)
        second = await service.publish(hub=hub, now=_NOW)

        assert second.revision == first.revision + 1
        assert second.request_id == second.revision
        sent_message = publisher.published[1][1]
        assert sent_message.request_id == second.revision

    @pytest.mark.asyncio
    async def test_a_floor_greater_than_the_previous_plus_one_wins(
        self, state, node_repository, hub_repository
    ):
        """채번기가 과거에 멈춰 있어도(예: 복구) `now` 가 그보다 앞서면 `now` 가 이긴다."""
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        state.hub_whitelist_revisions[hub.id] = 5
        publisher = _FakePublisher()
        service = _service(node_repository, hub_repository, publisher)

        result = await service.publish(hub=hub, now=_NOW)

        assert result.revision == int(_NOW.timestamp())

    @pytest.mark.asyncio
    async def test_a_floor_lower_than_the_previous_plus_one_loses(
        self, state, node_repository, hub_repository
    ):
        """직전 발급이 `floor` 보다 앞서 있으면 채번기가 이긴다 — 뒤로 안 물러난다."""
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        state.hub_whitelist_revisions[hub.id] = int(_NOW.timestamp()) + 100
        publisher = _FakePublisher()
        service = _service(node_repository, hub_repository, publisher)

        result = await service.publish(hub=hub, now=_NOW)

        assert result.revision == int(_NOW.timestamp()) + 101

    @pytest.mark.asyncio
    async def test_exceeding_the_limit_never_calls_the_counter(self, state, node_repository, hub_repository):
        """한도 초과면 번호를 아예 안 쓴다 — 채번기 상태가 그대로다."""
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        hub_repository.record_whitelist_report(hub_id=hub.id, report={"capacity": 0}, observed_at=_NOW)
        node = make_node(hub.id, mac_address="11:22:33:44:88:02")
        state.nodes[node.id] = node
        publisher = _FakePublisher()
        service = _service(node_repository, hub_repository, publisher)

        with pytest.raises(AppException):
            await service.publish(hub=hub, now=_NOW)

        assert hub.id not in state.hub_whitelist_revisions

    @pytest.mark.asyncio
    async def test_a_failed_broker_publish_still_consumes_the_number(
        self, state, node_repository, hub_repository
    ):
        """실패한 발행도 번호를 태운다 — 되돌리지 않는다(빈 번호는 무해하다)."""
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        failing_publisher = _FakePublisher(fail=True)
        service = _service(node_repository, hub_repository, failing_publisher)
        failed = await service.publish(hub=hub, now=_NOW)
        assert failed.published is False

        service_ok = _service(node_repository, hub_repository, _FakePublisher())
        second = await service_ok.publish(hub=hub, now=_NOW)

        assert second.revision == failed.revision + 1
