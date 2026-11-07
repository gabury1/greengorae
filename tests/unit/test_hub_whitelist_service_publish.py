"""`HubWhitelistService.publish` 단위 테스트.

목록 계산 → 한도 → revision · 명령 번호 → `SET_WHITELIST` 행을 세워 `dispatch`. 보내는 일은 제어
워커가 한다. 큐에 못 넣어도 행은 남고 「접수됨」이다. 한도 초과(`HUB_NODE_LIMIT_EXCEEDED`)는 행을
세우기 전에 갈린다.
"""

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.enums.command_type import CommandType
from app.core.domain.models.device.values.hub_whitelist_publication import HubWhitelistPublication
from app.core.domain.services.device.command_dispatch_service import CommandDispatchService
from app.core.domain.services.device.hub_whitelist_service import HubWhitelistService
from app.core.ports.contracts.control_job import ManualControlJob
from app.core.ports.contracts.hub_whitelist import UINT32_MAX
from tests.conftest import (
    FakeDeviceCommandRepository,
    FakeDeviceRepository,
    FakeHubRepository,
    FakeJobQueue,
    FakeNodeRepository,
    make_command_number_service,
    make_hub,
    make_node,
)

_NOW = datetime(2026, 9, 21, 12, 0, 0, tzinfo=timezone.utc)
HUB_MAC = "AA:BB:CC:DD:EE:00"
ACTOR = str(uuid4())


@pytest.fixture()
def state() -> FakeDeviceRepository:
    return FakeDeviceRepository()


@pytest.fixture()
def node_repository(state) -> FakeNodeRepository:
    return FakeNodeRepository(state)


@pytest.fixture()
def hub_repository(state) -> FakeHubRepository:
    return FakeHubRepository(state)


@pytest.fixture()
def commands() -> FakeDeviceCommandRepository:
    return FakeDeviceCommandRepository()


@pytest.fixture()
def queue() -> FakeJobQueue:
    return FakeJobQueue()


@pytest.fixture()
def service(node_repository, hub_repository, commands, queue) -> HubWhitelistService:
    return _service(node_repository, hub_repository, commands, queue)


def _service(node_repository, hub_repository, commands, queue) -> HubWhitelistService:
    return HubWhitelistService(
        node_repository,
        hub_repository,
        command_number_service=make_command_number_service(),
        command_dispatch_service=CommandDispatchService(device_command_repository=commands, job_queue=queue),
    )


async def _publish(service, hub, **kwargs):
    return await service.publish(hub=hub, now=_NOW, actor_member_id=ACTOR, **kwargs)


class TestPublishRecordsACommand:
    @pytest.mark.asyncio
    async def test_a_set_whitelist_row_is_recorded_and_handed_to_the_control_worker(
        self, state, service, commands, queue
    ):
        store_id = uuid4()
        hub = make_hub(store_id=store_id, mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        node = make_node(hub.id, mac_address="11:22:33:44:55:01")
        state.nodes[node.id] = node

        result = await _publish(service, hub)

        (row,) = commands.created
        assert row.command_type is CommandType.SET_WHITELIST
        assert row.is_pending()
        assert (row.hub_id, row.store_id, row.member_id) == (hub.id, store_id, UUID(ACTOR))
        assert row.payload["revision"] == result.revision == result.request_id == int(_NOW.timestamp())
        assert row.payload["addresses"] == ["11:22:33:44:55:01"]
        assert row.expires_at is None
        assert queue.jobs == [ManualControlJob(command_id=row.id)]
        assert result.published is True

    @pytest.mark.asyncio
    async def test_each_whitelist_takes_the_next_command_number_of_its_hub(self, state, service, commands):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub

        await _publish(service, hub)
        await _publish(service, hub)

        assert [row.cmd_id for row in commands.created] == [1, 2]

    @pytest.mark.asyncio
    async def test_a_queue_failure_still_leaves_the_row_and_is_accepted(
        self, state, node_repository, hub_repository, commands
    ):
        """큐에 못 넣어도 행은 남는다. 안 나간 명령은 와치독이 다시 넣는다."""
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        service = _service(node_repository, hub_repository, commands, FakeJobQueue(fail=True))

        result = await _publish(service, hub)

        assert len(commands.created) == 1
        assert result.published is True


class TestTheComputedList:
    @pytest.mark.asyncio
    async def test_retired_members_are_excluded(self, state, service, commands):
        """폐기 제외는 `HubWhitelistService.addresses_of` 가 진다 — 저장소는 판정하지 않는다."""
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        alive = make_node(hub.id, mac_address="11:22:33:44:55:01")
        retired = make_node(hub.id, mac_address="11:22:33:44:55:02")
        state.nodes[alive.id] = alive
        state.nodes[retired.id] = retired
        state.retired_node_macs.add(retired.mac_address)

        await _publish(service, hub)

        assert commands.created[0].payload["addresses"] == ["11:22:33:44:55:01"]

    @pytest.mark.asyncio
    async def test_a_hub_with_no_members_records_an_empty_list(self, state, service, commands):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub

        result = await _publish(service, hub)

        assert result.published is True
        assert commands.created[0].payload["addresses"] == []


class TestCapacityFromTheLastReport:
    @pytest.mark.asyncio
    async def test_no_report_uses_the_hard_limit_of_twelve(self, state, service, commands):
        """보고가 없으면 한도가 12다 — 12개는 통과, 13개째는 다음 테스트가 잰다."""
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        for i in range(12):
            node = make_node(hub.id, mac_address=f"11:22:33:44:66:{i:02x}")
            state.nodes[node.id] = node

        result = await _publish(service, hub)

        assert result.published is True
        assert len(commands.created[0].payload["addresses"]) == 12

    @pytest.mark.asyncio
    async def test_a_reported_capacity_narrows_the_limit_and_over_limit_raises(
        self, state, service, hub_repository, commands, queue
    ):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        hub_repository.record_whitelist_report(hub_id=hub.id, report={"capacity": 1}, observed_at=_NOW)
        for mac in ("11:22:33:44:77:01", "11:22:33:44:77:02"):
            node = make_node(hub.id, mac_address=mac)
            state.nodes[node.id] = node

        with pytest.raises(AppException) as exc:
            await _publish(service, hub)

        assert exc.value.error_code is DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED
        assert (commands.created, queue.jobs) == ([], []), "한도 초과면 행을 세우지 않는다"


class TestAfterCommitSwallowsOnlyTheLimitExceededException:
    """커밋 뒤 호출(배치·해제)에서 한도 초과는 예외가 아니라 published=false."""

    @pytest.mark.asyncio
    async def test_after_commit_true_returns_published_false_instead_of_raising(
        self, state, service, hub_repository, commands
    ):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        hub_repository.record_whitelist_report(hub_id=hub.id, report={"capacity": 1}, observed_at=_NOW)
        for mac in ("11:22:33:44:99:01", "11:22:33:44:99:02"):
            node = make_node(hub.id, mac_address=mac)
            state.nodes[node.id] = node

        result = await _publish(service, hub, after_commit=True)

        assert isinstance(result, HubWhitelistPublication)
        assert result.published is False
        assert result.revision == result.request_id == int(_NOW.timestamp())
        assert commands.created == [], "한도 초과면 행을 세우지 않는다(after_commit 이어도 같다)"

    @pytest.mark.asyncio
    async def test_after_commit_true_still_raises_a_real_validation_bug(self, state, service):
        """`after_commit=True` 가 삼키는 것은 정확히 HUB_NODE_LIMIT_EXCEEDED 뿐이다.

        진짜 프로그램 결함(채번기가 이미 계약 상한이라 다음 발급이 그 밖으로 나가는 경우)은
        커밋 뒤여도 그대로 올라가야 한다 — 그걸 삼키면 실제 버그가 조용히 발행 실패로 위장된다.
        """
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        state.hub_whitelist_revisions[hub.id] = UINT32_MAX  # 채번기가 이미 계약 상한

        with pytest.raises(ValueError):
            await _publish(service, hub, after_commit=True)

    @pytest.mark.asyncio
    async def test_after_commit_false_still_raises_the_limit_exceeded(self, state, service, hub_repository):
        """기본값(`after_commit=False`, 동기화 유즈케이스)은 지금처럼 그대로 409 다."""
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        hub_repository.record_whitelist_report(hub_id=hub.id, report={"capacity": 0}, observed_at=_NOW)
        node = make_node(hub.id, mac_address="11:22:33:44:99:03")
        state.nodes[node.id] = node

        with pytest.raises(AppException) as exc:
            await _publish(service, hub)  # after_commit 기본값 False

        assert exc.value.error_code is DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED


class TestLimitOf:
    """한도 조립 — `limit_of` 하나가 보고를 읽어 `limit_for` 를 재는지."""

    def test_no_report_at_all_defaults_to_the_hard_limit(self, service):
        assert service.limit_of(make_hub(mac_address=HUB_MAC).id) == 12

    def test_a_reported_capacity_narrows_the_limit(self, service, hub_repository):
        hub = make_hub(mac_address=HUB_MAC)
        hub_repository.record_whitelist_report(hub_id=hub.id, report={"capacity": 5}, observed_at=_NOW)

        assert service.limit_of(hub.id) == 5


class TestRevisionIsPerHubMonotonic:
    """`revision` 은 `now` 가 아니라 허브별 채번기가 정한다 — 같은 초 두 번도 갈린다."""

    @pytest.mark.asyncio
    async def test_publishing_twice_in_the_same_second_increments_the_revision(
        self, state, service, commands
    ):
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub

        first = await _publish(service, hub)
        second = await _publish(service, hub)

        assert second.revision == first.revision + 1
        assert second.request_id == second.revision
        assert commands.created[1].payload["revision"] == second.revision

    @pytest.mark.asyncio
    async def test_a_floor_greater_than_the_previous_plus_one_wins(self, state, service):
        """채번기가 과거에 멈춰 있어도(예: 복구) `now` 가 그보다 앞서면 `now` 가 이긴다."""
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        state.hub_whitelist_revisions[hub.id] = 5

        result = await _publish(service, hub)

        assert result.revision == int(_NOW.timestamp())

    @pytest.mark.asyncio
    async def test_a_floor_lower_than_the_previous_plus_one_loses(self, state, service):
        """직전 발급이 `floor` 보다 앞서 있으면 채번기가 이긴다 — 뒤로 안 물러난다."""
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        state.hub_whitelist_revisions[hub.id] = int(_NOW.timestamp()) + 100

        result = await _publish(service, hub)

        assert result.revision == int(_NOW.timestamp()) + 101

    @pytest.mark.asyncio
    async def test_exceeding_the_limit_never_calls_the_counter(self, state, service, hub_repository):
        """한도 초과면 번호를 아예 안 쓴다 — 채번기 상태가 그대로다."""
        hub = make_hub(mac_address=HUB_MAC)
        state.hubs[hub.id] = hub
        hub_repository.record_whitelist_report(hub_id=hub.id, report={"capacity": 0}, observed_at=_NOW)
        node = make_node(hub.id, mac_address="11:22:33:44:88:02")
        state.nodes[node.id] = node

        with pytest.raises(AppException):
            await _publish(service, hub)

        assert hub.id not in state.hub_whitelist_revisions
