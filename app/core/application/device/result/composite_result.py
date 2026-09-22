"""application · Result — 장치를 조합해 내보내는 모양(에어컨+노드, 허브+노드)."""

from pydantic import BaseModel, ConfigDict

from app.core.application.device.result.aircon_detail_result import AirconDetailResult
from app.core.application.device.result.hub_detail_result import HubDetailResult
from app.core.application.device.result.node_detail_result import NodeDetailResult
from app.core.ports.contracts.composite import AirconWithNodesView, HubWithNodesView


class AirconWithNodesResult(BaseModel):
    """에어컨 한 대와 거기 물린 노드 슬롯 둘.

    슬롯이 비어 있는 것이 정상이다 — 노드를 아직 안 붙인 에어컨도 화면에 떠야 한다.
    """

    model_config = ConfigDict(frozen=True)

    aircon: AirconDetailResult
    sensor_node: NodeDetailResult | None = None
    ir_node: NodeDetailResult | None = None

    @classmethod
    def of(cls, view: AirconWithNodesView) -> "AirconWithNodesResult":
        """조회 뷰에서 화면 모양으로 옮긴다 — 슬롯 구조는 그대로 둔다."""
        return cls(
            aircon=AirconDetailResult.of(view.aircon),
            sensor_node=NodeDetailResult.of(view.sensor_node) if view.sensor_node else None,
            ir_node=NodeDetailResult.of(view.ir_node) if view.ir_node else None,
        )


class HubWithNodesResult(BaseModel):
    """허브 한 대와 그 밑 노드 목록. 노드가 하나도 없는 허브도 유효하다."""

    model_config = ConfigDict(frozen=True)

    hub: HubDetailResult
    nodes: list[NodeDetailResult] = []

    @classmethod
    def of(cls, view: HubWithNodesView) -> "HubWithNodesResult":
        """조회 뷰에서 화면 모양으로 옮긴다."""
        return cls(
            hub=HubDetailResult.of(view.hub),
            nodes=[NodeDetailResult.of(node) for node in view.nodes],
        )
