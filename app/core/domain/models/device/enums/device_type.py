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
- NOTE **`NodeType` 을 import 하지 않는다**(Enum 부품 §2 *"어휘끼리도 참조하지 않는다"*).
  부분집합이라는 사실은 위 계약이 말하고, 그것이 지금도 참인지는 `tests/unit/test_device_type.py`
  의 집합 비교가 잰다 — 두 어휘를 잇는 변환 함수를 두는 것보다 넓은 검사다. 함수는 불려야 터지고
  집합 비교는 값이 늘기만 해도 터진다. 값이 같아 변환이 항등이라, 접을 일이 있는 자리(용도 전환
  하나뿐)는 `NodeType(device_type.value)` 로 그 자리에서 접는다.
"""

from enum import StrEnum


class DeviceType(StrEnum):
    HUB = "HUB"  # 매장의 관문 — 노드를 물고 서버와 말한다
    SENSOR_NODE = "SENSOR_NODE"  # 온도를 재서 보고한다
    IR_NODE = "IR_NODE"  # 에어컨으로 IR 을 쏜다
