"""조회 셋이 **엔티티째 응답을 흘리지 않는지** 재는 그물.

포트 뷰(`AirconWithNodesView`·`HubWithNodesView`)는 도메인 엔티티를 통째로 품는다 —
그 층에서는 자연스럽다("저장소가 무엇을 읽어 오는가"). 문제는 유즈케이스가 그것을 **그대로
흘려서** 엔티티 필드가 곧 API 계약이 되던 것이다. 격자 §2 가 이름까지 집어 지적한 자리다:
*"`setpoint_offset`·`install_note` 까지 나간다."*

NOTE 응답 바이트는 안 바뀐다. wire 스냅샷 셋이 그것을 잡는다 — 여기서는 **무엇이 나가는가**
   를 타입으로 잰다. 필드가 같으면 바이트가 같아서 wire 로는 구별할 수 없다(2026-08-05
   허브 쪽에서 뮤테이션이 안 물어 배운 것).
"""

from uuid import uuid4

from app.core.application.device.result.aircon_detail_result import AirconDetailResult
from app.core.application.device.result.composite_result import AirconWithNodesResult, HubWithNodesResult
from app.core.application.device.result.hub_detail_result import HubDetailResult
from app.core.application.device.result.node_detail_result import NodeDetailResult
from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.ports.contracts.composite import AirconWithNodesView, HubWithNodesView
from tests.conftest import make_aircon, make_hub, make_node


class _AirconWithInternal(Aircon):
    internal_note: str = "새면 안 되는 값"


class _NodeWithInternal(Node):
    internal_note: str = "새면 안 되는 값"


class TestAirconWithNodes:
    def test_슬롯_구조를_그대로_옮긴다(self):
        store_id = uuid4()
        aircon = make_aircon(store_id)
        hub = make_hub(store_id=store_id)
        sensor = make_node(hub.id, aircon_id=aircon.id, node_type="SENSOR_NODE")
        view = AirconWithNodesView(aircon=aircon, sensor_node=sensor, ir_node=None)

        result = AirconWithNodesResult.of(view)

        assert isinstance(result.aircon, AirconDetailResult)
        assert isinstance(result.sensor_node, NodeDetailResult)
        assert result.ir_node is None, "미배정 슬롯은 None 이 정상이다"

    def test_도메인에_필드가_늘어도_안_샌다(self):
        store_id = uuid4()
        leaky_aircon = _AirconWithInternal(**make_aircon(store_id).model_dump())
        hub = make_hub(store_id=store_id)
        leaky_node = _NodeWithInternal(
            **make_node(hub.id, aircon_id=leaky_aircon.id, node_type="IR_NODE").model_dump()
        )
        view = AirconWithNodesView(aircon=leaky_aircon, ir_node=leaky_node)

        dumped = AirconWithNodesResult.of(view).model_dump()

        assert "internal_note" not in dumped["aircon"]
        assert "internal_note" not in dumped["ir_node"]


class TestHubWithNodes:
    def test_노드_목록을_그대로_옮긴다(self):
        hub = make_hub(store_id=uuid4())
        nodes = [
            make_node(hub.id, node_type="SENSOR_NODE", mac_address="11:22:33:44:55:01"),
            make_node(hub.id, node_type="IR_NODE", mac_address="11:22:33:44:55:02"),
        ]

        result = HubWithNodesResult.of(HubWithNodesView(hub=hub, nodes=nodes))

        assert isinstance(result.hub, HubDetailResult)
        assert len(result.nodes) == 2
        assert all(isinstance(n, NodeDetailResult) for n in result.nodes)

    def test_노드가_없어도_유효하다(self):
        hub = make_hub(store_id=uuid4())

        result = HubWithNodesResult.of(HubWithNodesView(hub=hub, nodes=[]))

        assert result.nodes == []


class TestUsecasesReturnResult:
    """유즈케이스가 **뷰가 아니라 Result** 를 돌려주는지 — wire 로는 못 재는 자리다."""

    def test_에어컨_상세(self, get_aircon_detail_usecase, fake_repo, fake_store_queries):
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon

        result = get_aircon_detail_usecase.execute(store_id, aircon.id)

        assert isinstance(result, AirconWithNodesResult)
        assert not isinstance(result, AirconWithNodesView), "뷰가 그대로 나간다"

    def test_에어컨_목록(self, list_aircons_with_nodes_usecase, fake_repo, fake_store_queries):
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        aircon = make_aircon(store_id)
        fake_repo.aircons[aircon.id] = aircon

        items = list_aircons_with_nodes_usecase.execute(store_id)

        assert items and all(isinstance(i, AirconWithNodesResult) for i in items)

    def test_허브_상세(self, get_hub_detail_usecase, fake_repo, fake_store_queries):
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub

        result = get_hub_detail_usecase.execute(store_id, hub.id)

        assert isinstance(result, HubWithNodesResult)
