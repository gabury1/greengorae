"""device 유스케이스 22종의 happy·에러 경로 — 라우터·DB 없이 가짜 저장소로.

에어컨 CRUD · 허브 할당/해제 · 노드 페어링 · 명령 6종을 단순 위임과 복합 오케스트레이션
양쪽으로 잰다. 사라지면 유스케이스가 저장소·서비스를 어떤 순서로 부르는지 아무도 안 잰다.

NOTE 표제가 한동안 거짓이었다 — "미구현 상태에서 실패해야 함"은 TDD 착수 시점 문구인데
      대상은 전부 구현됐고 이 파일은 초록으로 도는 회귀 그물이다(2026-08-07 감사).
NOTE 위치가 `tests/unit/` 밖 루트다. 갈래 구조에서 벗어나 있어 옮길 후보지만,
      옮기면 import 경로가 바뀌므로 별건으로 둔다.
"""

import pytest
from datetime import datetime, timezone
from uuid import uuid4
from decimal import Decimal

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.values.node_pairing import NodePairing
from tests.conftest import make_hub, make_node, make_aircon


# ===========================================================================
# Dashboard Usecases
# ===========================================================================


class TestCreateAirconUsecase:
    def test_create_aircon_usecase_success(self, create_aircon_usecase, fake_repo, fake_store_queries):
        """매장이 존재하면 유스케이스가 Aircon을 생성해서 반환해야 한다."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)

        result = create_aircon_usecase.execute(
            admin=DEVICE_ADMIN,
            store_id=store_id,
            name="홀 에어컨",
            brand="WINIA",
            protocol="TCL112AC",
            rated_kw=Decimal("2.5"),
        )

        assert result.store_id == store_id
        assert result.name == "홀 에어컨"
        assert result.brand == "WINIA"
        assert result.protocol == "TCL112AC"
        assert result.rated_kw == Decimal("2.5")


class TestListAirconsWithNodesUsecase:
    def test_list_aircons_with_nodes_usecase_success(
        self,
        list_aircons_with_nodes_usecase,
        fake_repo,
        fake_store_queries,
    ):
        """매장에 에어컨 2개가 있으면 2개의 항목을 반환해야 한다."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        aircon1 = make_aircon(store_id, name="에어컨 A")
        aircon2 = make_aircon(store_id, name="에어컨 B")
        fake_repo.aircons[aircon1.id] = aircon1
        fake_repo.aircons[aircon2.id] = aircon2

        result = list_aircons_with_nodes_usecase.execute(store_id)

        assert len(result) == 2


class TestGetAirconDetailUsecase:
    def test_get_aircon_detail_usecase_found(self, get_aircon_detail_usecase, fake_repo, fake_store_queries):
        """에어컨과 노드가 있을 때 AirconWithNodesView를 반환해야 한다."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon
        sensor = make_node(
            hub.id,
            aircon_id=aircon.id,
            node_type="SENSOR_NODE",
            mac_address="11:22:33:44:55:01",
        )
        fake_repo.nodes[sensor.id] = sensor

        result = get_aircon_detail_usecase.execute(store_id, aircon.id)

        assert result is not None
        assert result.aircon.id == aircon.id

    def test_get_aircon_detail_usecase_not_found(
        self,
        get_aircon_detail_usecase,
        fake_repo,
        fake_store_queries,
    ):
        """존재하지 않는 aircon_id로 조회하면 None을 반환해야 한다."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)

        result = get_aircon_detail_usecase.execute(store_id, uuid4())

        assert result is None


class TestDeleteAirconUsecase:
    def test_delete_aircon_usecase_success(self, delete_aircon_usecase, fake_repo, fake_store_queries):
        """에어컨에 노드 2개가 페어링된 경우: 삭제 시 unpair + 에어컨 제거, 2 반환."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon
        node1 = make_node(
            hub.id,
            aircon_id=aircon.id,
            node_type="SENSOR_NODE",
            mac_address="11:22:33:44:55:01",
        )
        node2 = make_node(
            hub.id,
            aircon_id=aircon.id,
            node_type="IR_NODE",
            mac_address="11:22:33:44:55:02",
        )
        fake_repo.nodes[node1.id] = node1
        fake_repo.nodes[node2.id] = node2

        unpaired_count = delete_aircon_usecase.execute(DEVICE_ADMIN, store_id, aircon.id)

        assert unpaired_count == 2
        assert aircon.id not in fake_repo.aircons
        assert fake_repo.nodes[node1.id].aircon_id is None
        assert fake_repo.nodes[node2.id].aircon_id is None


class TestPairNodesWithAirconUsecase:
    def test_pair_nodes_with_aircon_usecase_success(
        self,
        pair_nodes_with_aircon_usecase,
        fake_repo,
        fake_store_queries,
    ):
        """미배정 센서/IR 노드 2개를 에어컨에 페어링하면 aircon_id가 설정되어야 한다."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon
        sensor = make_node(
            hub.id,
            aircon_id=None,
            node_type="SENSOR_NODE",
            mac_address="11:22:33:44:55:01",
        )
        ir = make_node(
            hub.id,
            aircon_id=None,
            node_type="IR_NODE",
            mac_address="11:22:33:44:55:02",
        )
        fake_repo.nodes[sensor.id] = sensor
        fake_repo.nodes[ir.id] = ir

        pair_nodes_with_aircon_usecase.execute(
            admin=DEVICE_ADMIN,
            aircon_id=aircon.id,
            pairings=[
                NodePairing(node_type="SENSOR_NODE", node_id=sensor.id),
                NodePairing(node_type="IR_NODE", node_id=ir.id),
            ],
        )

        assert fake_repo.nodes[sensor.id].aircon_id == aircon.id
        assert fake_repo.nodes[ir.id].aircon_id == aircon.id

    def test_pair_nodes_with_aircon_usecase_conflict(
        self,
        pair_nodes_with_aircon_usecase,
        fake_repo,
        fake_store_queries,
    ):
        """이미 다른 에어컨에 페어링된 노드를 페어링 시도하면 NODE_ALREADY_PAIRED 예외."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        other_aircon = make_aircon(store_id, name="다른 에어컨")
        target_aircon = make_aircon(store_id, name="대상 에어컨")
        fake_repo.aircons[other_aircon.id] = other_aircon
        fake_repo.aircons[target_aircon.id] = target_aircon
        already_paired = make_node(
            hub.id,
            aircon_id=other_aircon.id,
            node_type="SENSOR_NODE",
            mac_address="11:22:33:44:55:01",
        )
        fake_repo.nodes[already_paired.id] = already_paired

        with pytest.raises(AppException) as exc_info:
            pair_nodes_with_aircon_usecase.execute(
                admin=DEVICE_ADMIN,
                aircon_id=target_aircon.id,
                pairings=[NodePairing(node_type="SENSOR_NODE", node_id=already_paired.id)],
            )

        assert exc_info.value.error_code == DeviceErrorCode.NODE_ALREADY_PAIRED


class TestUnpairNodeFromAirconUsecase:
    def test_unpair_node_from_aircon_usecase_success(
        self,
        unpair_node_from_aircon_usecase,
        fake_repo,
        fake_store_queries,
    ):
        """에어컨에 페어링된 노드를 unpair하면 node.aircon_id가 None이 되어야 한다."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon
        node = make_node(hub.id, aircon_id=aircon.id, node_type="SENSOR_NODE")
        fake_repo.nodes[node.id] = node

        unpair_node_from_aircon_usecase.execute(admin=DEVICE_ADMIN, node_id=node.id, aircon_id=aircon.id)

        assert fake_repo.nodes[node.id].aircon_id is None


class TestListHubsUsecase:
    def test_list_hubs_usecase_success(self, list_hubs_usecase, fake_repo, fake_store_queries):
        """매장에 허브 2개가 있으면 2개를 반환해야 한다."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub1 = make_hub(store_id=store_id, mac_address="AA:BB:CC:DD:EE:01")
        hub2 = make_hub(store_id=store_id, mac_address="AA:BB:CC:DD:EE:02")
        fake_repo.hubs[hub1.id] = hub1
        fake_repo.hubs[hub2.id] = hub2

        result = list_hubs_usecase.execute(store_id)

        assert len(result) == 2


class TestAssignHubUsecase:
    def test_assign_hub_usecase_success(self, assign_hub_usecase, fake_repo, fake_store_queries):
        """미할당 허브에 store_id와 name을 할당하면 hub.store_id가 설정되어야 한다."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=None, mac_address="AA:BB:CC:DD:EE:00")
        fake_repo.hubs[hub.id] = hub
        fake_repo._hub_mac_index["AA:BB:CC:DD:EE:00"] = hub.id

        assign_hub_usecase.execute(DEVICE_ADMIN, "AA:BB:CC:DD:EE:00", store_id, "매장 허브")

        assert fake_repo.hubs[hub.id].store_id == store_id


class TestGetHubDetailUsecase:
    def test_get_hub_detail_usecase_success(self, get_hub_detail_usecase, fake_repo, fake_store_queries):
        """허브와 노드가 있으면 HubWithNodesView를 반환해야 한다."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        fake_repo._hub_mac_index[hub.mac_address] = hub.id
        node1 = make_node(
            hub.id,
            node_type="SENSOR_NODE",
            mac_address="11:22:33:44:55:01",
        )
        node2 = make_node(hub.id, node_type="IR_NODE", mac_address="11:22:33:44:55:02")
        fake_repo.nodes[node1.id] = node1
        fake_repo.nodes[node2.id] = node2

        result = get_hub_detail_usecase.execute(store_id, hub.id)

        assert result is not None
        assert result.hub.id == hub.id
        assert len(result.nodes) == 2


class TestUnassignHubUsecase:
    def test_unassign_hub_usecase_success(self, unassign_hub_usecase, fake_repo, fake_store_queries):
        """허브 할당 해제 시 hub.store_id가 None이 되고, 노드 unpair 수를 반환해야 한다."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        fake_repo._hub_mac_index[hub.mac_address] = hub.id
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon
        node1 = make_node(
            hub.id,
            aircon_id=aircon.id,
            node_type="SENSOR_NODE",
            mac_address="11:22:33:44:55:01",
        )
        node2 = make_node(
            hub.id,
            aircon_id=aircon.id,
            node_type="IR_NODE",
            mac_address="11:22:33:44:55:02",
        )
        fake_repo.nodes[node1.id] = node1
        fake_repo.nodes[node2.id] = node2

        unpaired_count = unassign_hub_usecase.execute(DEVICE_ADMIN, hub.id, store_id)

        assert fake_repo.hubs[hub.id].store_id is None
        assert unpaired_count == 2
        assert fake_repo.nodes[node1.id].aircon_id is None
        assert fake_repo.nodes[node2.id].aircon_id is None

    def test_unassign_hub_usecase_reads_the_hub_row_once(
        self, unassign_hub_usecase, fake_repo, fake_hub_repo, fake_store_queries
    ):
        """허브 행을 **한 번만** 읽는다 — 감사에 실을 MAC 을 해제가 함께 돌려주기 때문이다.

        유즈케이스가 자기 몫으로 한 번 더 읽으면 매장 경계도 거기서 손으로 다시 치게 되고,
        그 두 번째 판정이 서비스와 갈리는 순간 남의 매장 허브가 해제된다. 읽기 횟수가 곧
        그 자리가 하나인지를 말한다.
        """
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        fake_repo._hub_mac_index[hub.mac_address] = hub.id

        reads = []
        stored_find = fake_hub_repo.find

        def counting_find(**kwargs):
            reads.append(kwargs["hub_id"])
            return stored_find(**kwargs)

        fake_hub_repo.find = counting_find

        unassign_hub_usecase.execute(DEVICE_ADMIN, hub.id, store_id)

        assert reads == [hub.id], f"허브 행을 {len(reads)}번 읽었다 — 같은 행을 두 번 읽고 있다"

    def test_unassign_hub_usecase_refuses_a_hub_of_another_store(
        self, unassign_hub_usecase, fake_repo, fake_store_queries
    ):
        """남의 매장 허브는 여전히 HUB_NOT_FOUND 다 — 경계 판정이 서비스 한 자리로 간 뒤에도.

        이 단언이 무너지면 남의 매장 허브가 실제로 해제된다. 판정 자리를 옮기는 변경이
        조용히 통과하지 않게 유즈케이스 높이에서도 잰다.
        """
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        fake_repo._hub_mac_index[hub.mac_address] = hub.id

        with pytest.raises(AppException) as exc_info:
            unassign_hub_usecase.execute(DEVICE_ADMIN, hub.id, uuid4())

        assert exc_info.value.error_code == DeviceErrorCode.HUB_NOT_FOUND
        assert fake_repo.hubs[hub.id].store_id == store_id, "거절했는데 소속이 풀렸다"


class TestListUnassignedNodesUsecase:
    def test_list_unassigned_nodes_usecase(
        self,
        list_unassigned_nodes_usecase,
        fake_repo,
        fake_store_queries,
    ):
        """매장 허브에 미배정 노드 1개가 있으면 그 노드를 반환해야 한다."""
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub
        node = make_node(hub.id, aircon_id=None, node_type="SENSOR_NODE")
        fake_repo.nodes[node.id] = node

        result = list_unassigned_nodes_usecase.execute(store_id)

        assert len(result) == 1
        assert result[0].id == node.id


class TestListUnassignedHubsUsecase:
    def test_list_unassigned_hubs_usecase(
        self,
        list_unassigned_hubs_usecase,
        fake_repo,
    ):
        """미할당 허브 2개가 있으면 2개를 반환해야 한다."""
        hub1 = make_hub(store_id=None, mac_address="AA:BB:CC:DD:EE:01")
        hub2 = make_hub(store_id=None, mac_address="AA:BB:CC:DD:EE:02")
        fake_repo.hubs[hub1.id] = hub1
        fake_repo.hubs[hub2.id] = hub2

        result = list_unassigned_hubs_usecase.execute()

        assert len(result) == 2


# ===========================================================================
# Device Usecases
# ===========================================================================

# 명령 계열 유즈케이스는 **누가 시켰는지**를 감사로 남기므로 세션을 받는다.
# 그 감사가 실제로 남는지는 `tests/unit/test_device_command_audit.py` 가 잰다 —
# 여기서는 명령이 나가는 것만 보고, 인자는 자리를 맞추는 용도다.
DEVICE_ADMIN = DashboardSession(
    member_id="admin-usecase-test", email="admin@example.com", is_platform_admin=True
)

# `set-interval`·`set-protocol` 은 2026-08-04 부터 보내기 전에 대상을 확인한다
# (`NodeService.resolve_node_on_hub`) — 실재하는 허브와 그 허브의 노드가 있어야 한다.
_SEED_HUB_MAC = "AA:BB:CC:DD:EE:00"
_SEED_NODE_MAC = "AA:BB:CC:DD:EE:01"


@pytest.fixture
def seeded_hub(fake_repo):
    hub = make_hub(store_id=uuid4(), mac_address=_SEED_HUB_MAC)
    fake_repo.hubs[hub.id] = hub
    # MAC 인덱스는 실 어댑터의 `uq_hubs_mac_address` 자리다 — dict 에만 넣으면
    # MAC 으로 찾는 경로가 조용히 못 찾는다.
    fake_repo._hub_mac_index[hub.mac_address] = hub.id
    node = make_node(hub_id=hub.id, mac_address=_SEED_NODE_MAC)
    fake_repo.nodes[node.id] = node
    return hub


class TestSetProtocolUsecase:
    @pytest.mark.asyncio
    async def test_set_protocol_usecase_success(
        self,
        set_protocol_usecase,
        fake_command_service,
        seeded_hub,
    ):
        """SET_PROTOCOL 명령이 FakeCommandService에 1건 전송되어야 한다."""
        await set_protocol_usecase.execute(DEVICE_ADMIN, _SEED_HUB_MAC, _SEED_NODE_MAC, "TCL112AC")

        assert len(fake_command_service.sent_commands) == 1
        envelope = fake_command_service.sent_commands[0]
        assert envelope.hub_id == _SEED_HUB_MAC
        assert any(cmd.type == "SET_PROTOCOL" for cmd in envelope.commands)


class TestSetIntervalUsecase:
    @pytest.mark.asyncio
    async def test_set_interval_usecase_success(
        self,
        set_interval_usecase,
        fake_command_service,
        seeded_hub,
    ):
        """SET_INTERVAL 명령이 전송되고 payload에 interval_sec이 포함되어야 한다."""
        await set_interval_usecase.execute(DEVICE_ADMIN, _SEED_HUB_MAC, _SEED_NODE_MAC, 30)

        assert len(fake_command_service.sent_commands) == 1
        envelope = fake_command_service.sent_commands[0]
        interval_cmds = [cmd for cmd in envelope.commands if cmd.type == "SET_INTERVAL"]
        assert len(interval_cmds) == 1
        assert interval_cmds[0].payload.get("interval_sec") == 30


class TestResetNodeUsecase:
    @pytest.mark.asyncio
    async def test_reset_node_usecase_success(
        self,
        reset_node_usecase,
        fake_command_service,
    ):
        """RESET 명령이 FakeCommandService에 1건 전송되어야 한다."""
        await reset_node_usecase.execute(DEVICE_ADMIN, "hub-001", "AA:BB:CC:DD:EE:01")

        assert len(fake_command_service.sent_commands) == 1
        envelope = fake_command_service.sent_commands[0]
        assert any(cmd.type == "RESET" for cmd in envelope.commands)


class TestResetHubUsecase:
    @pytest.mark.asyncio
    async def test_reset_hub_usecase_success(
        self,
        reset_hub_usecase,
        fake_command_service,
    ):
        """HUB_RESET 명령이 FakeCommandService에 1건 전송되어야 한다."""
        await reset_hub_usecase.execute(DEVICE_ADMIN, "hub-001")

        assert len(fake_command_service.sent_commands) == 1
        envelope = fake_command_service.sent_commands[0]
        assert any(cmd.type == "HUB_RESET" for cmd in envelope.commands)


class TestHubStatusUsecase:
    @pytest.mark.asyncio
    async def test_hub_status_usecase_success(
        self,
        hub_status_usecase,
        fake_command_service,
    ):
        """HUB_STATUS 명령이 FakeCommandService에 1건 전송되어야 한다."""
        await hub_status_usecase.execute(DEVICE_ADMIN, "AA:BB:CC:DD:EE:00")

        assert len(fake_command_service.sent_commands) == 1
        envelope = fake_command_service.sent_commands[0]
        assert any(cmd.type == "HUB_STATUS" for cmd in envelope.commands)

    @pytest.mark.asyncio
    async def test_hub_status_usecase_resolves_uuid_to_mac(
        self,
        hub_status_usecase,
        fake_command_service,
        fake_hub_repo,
    ):
        """회귀: UUID(hub_id)를 raw로 넘기던 버그 방지.

        허브는 자기 MAC 토픽만 구독하므로 UUID로 발행하면 명령이 유실된다.
        UUID를 넘겨도 발행 대상 hub_id는 반드시 MAC으로 해석돼야 한다.
        """
        hub = fake_hub_repo.announce(
            Hub.provision(mac_address="AA:BB:CC:DD:EE:00", now=datetime.now(timezone.utc))
        )

        await hub_status_usecase.execute(DEVICE_ADMIN, str(hub.id))

        assert len(fake_command_service.sent_commands) == 1
        envelope = fake_command_service.sent_commands[0]
        # 버그가 있으면 envelope.hub_id == str(hub.id) (UUID) → 이 단언에서 실패
        assert envelope.hub_id == hub.mac_address
        assert envelope.hub_id != str(hub.id)


class TestTestUsecase:
    @pytest.mark.asyncio
    async def test_test_usecase_success(self, test_usecase, fake_command_service):
        """TEST 명령이 FakeCommandService에 1건 전송되어야 한다."""
        await test_usecase.execute(DEVICE_ADMIN, "AA:BB:CC:DD:EE:00", "AA:BB:CC:DD:EE:01", led=True)

        assert len(fake_command_service.sent_commands) == 1
        envelope = fake_command_service.sent_commands[0]
        test_cmds = [cmd for cmd in envelope.commands if cmd.type == "TEST"]
        assert len(test_cmds) == 1
        assert test_cmds[0].payload.get("led") is True

    @pytest.mark.asyncio
    async def test_test_usecase_resolves_uuid_to_mac(
        self,
        test_usecase,
        fake_command_service,
        fake_hub_repo,
    ):
        """회귀: UUID(hub_id)를 raw로 넘기던 버그 방지.

        허브는 자기 MAC 토픽만 구독하므로 UUID로 발행하면 명령이 유실된다.
        UUID를 넘겨도 발행 대상 hub_id는 반드시 MAC으로 해석돼야 한다.
        """
        hub = fake_hub_repo.announce(
            Hub.provision(mac_address="AA:BB:CC:DD:EE:00", now=datetime.now(timezone.utc))
        )

        await test_usecase.execute(DEVICE_ADMIN, str(hub.id), "AA:BB:CC:DD:EE:01")

        assert len(fake_command_service.sent_commands) == 1
        envelope = fake_command_service.sent_commands[0]
        # 버그가 있으면 envelope.hub_id == str(hub.id) (UUID) → 이 단언에서 실패
        assert envelope.hub_id == hub.mac_address
        assert envelope.hub_id != str(hub.id)
