"""ports · View — 장치 엔티티를 조합해 돌려주는 조회 투영(에어컨+노드, 허브+노드).

리포지토리 포트가 "에어컨 하나와 거기 매핑된 노드들", "허브 하나와 그 밑 노드 목록"을
한 덩어리로 반환할 때 쓰는 투영이다. 도메인 엔티티(Aircon·Hub·Node)를 그대로 품고
관계만 얹으며, 불변식을 새로 강제하지 않는다(validator 0).

- 미배정이 정상 상태다: 센서/IR 노드 슬롯은 Optional, 허브의 노드 목록은 빈 리스트 가능.
- node_type→슬롯 매핑 규칙은 from_nodes 한 곳에만 둔다 — 저장소 조립부에
  "SENSOR_NODE"/"IR_NODE" 리터럴이 흩어지지 않게 하려는 것.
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
