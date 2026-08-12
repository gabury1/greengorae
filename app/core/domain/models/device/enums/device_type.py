"""domain · Enum — 기기 종류.

기기 대장(`devices`) 한 줄이 **무슨 물건인가**를 가르는 어휘. `devices.device_type` 컬럼이
담는 값의 정본이다. 물건의 종류는 조립한 사람이 정한다 — 기기가 보고로 자기신고하는 값이 아니다.

- `HUB` 매장에 놓여 노드를 BLE 로 물고 서버와 MQTT 로 말한다 / `SENSOR_NODE` 온도를 재서
  보고한다 / `IR_NODE` 에어컨으로 IR 을 쏜다
- 저장 제약과 짝이다 — `devices` 의 CHECK 가 같은 목록을 들고 있다.
- **`NodeType` 은 이 어휘의 부분집합이다** — `SENSOR_NODE`·`IR_NODE` 둘이 값까지 같다.
  `nodes.node_type` 은 **컬럼 이름을 그대로 둔다**(슬롯 인덱스 `uq_nodes_active_aircon_type`
  이 그 이름으로 서 있고, 개명은 API 파괴적이다). 대신 값이 복합 FK
  `(mac_address, node_type) → devices (mac_address, device_type)` 로 이 어휘를 참조한다.
  즉 **`devices.device_type` 이 정본, `nodes.node_type` 은 DB 가 일치를 강제하는 사본**이다.
- **하나로 합치지 않는다.** 합치면 `nodes.node_type` 에 `HUB` 가 들어갈 수 있게 되어 CHECK 가
  헐거워진다. 허브와 노드는 테이블이 다르고 서로 전환되지도 않는다(`hubs` ↔ `nodes` 전환은
  삭제 후 재등록이다).
- ⚠️ 어휘가 다른 어휘를 참조하는 것은 이 레포의 통례가 아니다(Enum 부품 §2 *"어휘끼리도 참조하지
  않는다"*). 여기서 예외를 두는 근거: 둘의 관계가 판정이 아니라 **포함**이고 값이 같아 변환이
  항등이다. 그 항등을 제3의 자리에 두면 두 어휘가 어긋나도 아무도 안 잡는다. 참조는
  `DeviceType → NodeType` 한 방향뿐이라 순환이 없다.
"""

from enum import StrEnum

from app.core.domain.models.device.enums.node_type import NodeType


class DeviceType(StrEnum):
    HUB = "HUB"  # 매장의 관문 — 노드를 물고 서버와 말한다
    SENSOR_NODE = "SENSOR_NODE"  # 온도를 재서 보고한다
    IR_NODE = "IR_NODE"  # 에어컨으로 IR 을 쏜다

    @classmethod
    def from_node_type(cls, node_type: NodeType) -> "DeviceType":
        """노드 어휘 한 값을 대장 어휘로 올린다.

        값이 같으므로 변환이 아니라 **좁은 어휘에서 넓은 어휘로 자리를 옮기는 것**이다. 그래서
        매핑표를 두지 않고 값으로 접는다 — `NodeType` 에 값이 하나 늘었는데 이쪽이 안 따라오면
        그 순간 `ValueError` 로 터진다. 표를 두면 조용히 빠뜨린 채로 돈다.
        """
        return cls(node_type.value)
