"""`HubWhitelistPublishService` 단위 테스트 — 3단계 G1.

목록 계산 → 한도 → 메시지 조립 → 발행. 발행 실패(브로커)는 삼키고 `published=False`,
메시지 조립 실패(`HUB_NODE_LIMIT_EXCEEDED`)는 삼키지 않는다(허브 화이트리스트 설계 §3 D12).
"""

from datetime import datetime, timezone

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.application.device.hub.whitelist_publish import (
    HubWhitelistPublishResult,
    HubWhitelistPublishService,
)
from app.core.domain.services.device.hub_whitelist_service import HubWhitelistService
from app.core.ports.contracts.hub_whitelist import WhitelistReplaceMessage
from tests.conftest import FakeDeviceRepository, FakeHubRepository, FakeNodeRepository, make_hub, make_node

_NOW = datetime(2026, 9, 21, 12, 0, 0, tzinfo=timezone.utc)
HUB_MAC = "AA:BB:CC:DD:EE:00"


class _FakePublisher:
    """`HubWhitelistPublisher` 포트의 대역 — 성공/실패를 스위치 하나로 흉내낸다."""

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
def node_repository(state) -> FakeNodeRepository:
    return FakeNodeRepository(state)


@pytest.fixture()
def hub_repository(state) -> FakeHubRepository:
    return FakeHubRepository(state)


def _service(node_repository, hub_repository, publisher, *, now=_NOW) -> HubWhitelistPublishService:
    return HubWhitelistPublishService(
        node_repository, hub_repository, HubWhitelistService(), publisher, clock=lambda: now
    )


class TestPublishHappyPath:
    @pytest.mark.asyncio
    async def test_publishes_the_computed_list(self, state, node_repository, hub_repository):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        node = make_node(hub.id, mac_address="11:22:33:44:55:01")
        state.nodes[node.id] = node
        publisher = _FakePublisher()
        service = _service(node_repository, hub_repository, publisher)

        result = await service.publish(hub=hub)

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

        await service.publish(hub=hub)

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

        result = await service.publish(hub=hub)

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

        result = await service.publish(hub=hub)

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
            await service.publish(hub=hub)

        assert exc.value.error_code is DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED
        assert publisher.published == [], "조립 실패는 발행 시도 자체를 안 한다"


class TestBrokerFailureIsSwallowedButValidationIsNot:
    @pytest.mark.asyncio
    async def test_broker_failure_returns_published_false(self, state, node_repository, hub_repository):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        publisher = _FakePublisher(fail=True)
        service = _service(node_repository, hub_repository, publisher)

        result = await service.publish(hub=hub)

        assert isinstance(result, HubWhitelistPublishResult)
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
            await service.publish(hub=hub)

        assert exc.value.error_code is DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED
