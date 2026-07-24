"""에어컨·허브 조회 결과를 조합한 read model 모음.

핵심 책임:
- AirconWithNodesView: 한 에어컨과 그에 매핑된 센서 노드/IR 노드를 한 뷰로 묶는다(둘 다 미배정 가능 → Optional).
- HubWithNodesView: 한 허브와 그 밑에 붙은 노드 목록을 묶는다(노드 없을 수 있음 → 기본 빈 리스트).
주요 협력자: domain.models.device의 Aircon·Hub·Node 엔티티. 포트가 조회 결과를 담아 반환하는 read model(도메인 불변식 없음 — validator 0).
"""

from pydantic import BaseModel
from typing import Iterable, Optional
from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node


class AirconWithNodesView(BaseModel):
    aircon: Aircon
    # 센서/IR 노드는 아직 매핑 안 됐을 수 있어 Optional — 미배정 에어컨도 표현 가능해야 함
    sensor_node: Optional[Node] = None
    ir_node: Optional[Node] = None

    @classmethod
    def from_nodes(cls, aircon: Aircon, nodes: Iterable[Node]) -> "AirconWithNodesView":
        """에어컨의 노드 목록을 '센서 0/1 + IR 0/1' 슬롯 구조로 조립한다.

        node_type→슬롯 매핑 규칙을 한 곳에 고정 — 저장소 조립부
        (find_aircon(s)_with_nodes)에 "SENSOR_NODE"/"IR_NODE" 리터럴이 흩어지지
        않게 한다. 같은 타입이 여럿이면 뒤 노드가 슬롯을 차지한다(기존 저장소
        dict 조립의 last-wins 동작 보존).
        """
        by_type: dict[NodeType, Node] = {node.node_type: node for node in nodes}
        return cls(
            aircon=aircon,
            sensor_node=by_type.get(NodeType.SENSOR_NODE),
            ir_node=by_type.get(NodeType.IR_NODE),
        )


class HubWithNodesView(BaseModel):
    hub: Hub
    # 노드 0개인 허브도 유효 → 가변 기본값이지만 pydantic이 인스턴스마다 새 리스트를 만들어 공유 위험 없음
    nodes: list[Node] = []
