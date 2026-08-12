"""domain · Enum — 노드 종류.

노드 한 대가 무엇을 하는 말단인지를 가르는 어휘. `nodes.node_type` 컬럼이 담는 값의 정본이고,
**에어컨의 슬롯을 가르는 축**이기도 하다 — 에어컨 한 대에 살아있는 노드는 타입별로 하나다.

- `SENSOR_NODE` 온도를 재서 보고한다 / `IR_NODE` 에어컨으로 IR 을 쏜다
- 저장 제약과 짝이다 — `ck_nodes_node_type` 이 같은 목록을 들고 있다.
- 슬롯 규칙이 문자열 리터럴로 저장소·유스케이스에 흩어지지 않게 여기 한 곳에 못박는다.
- 문자열 하위형이라 raw 문자열로 비교하는 소비자와 그대로 호환된다(`Node.is_type`).
"""

from enum import StrEnum


class NodeType(StrEnum):
    SENSOR_NODE = "SENSOR_NODE"  # 온도를 재서 보고한다
    IR_NODE = "IR_NODE"  # 에어컨으로 IR 을 쏜다
