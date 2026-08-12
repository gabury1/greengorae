"""domain · Enum — 명령이 못 나가는 이유.

명령 대상까지의 길이 어디서 끊겼는지를 가르는 어휘. `DeviceCommand.why_unreachable` 이
돌려주는 값의 정본이다. 화면에 그대로 나가지는 않고(지금은 전부 하나의 404 로 접힌다)
로그와 앞으로의 에러 갈래가 이 어휘를 쓴다.

- 저장 컬럼이 없다 — 이 어휘는 판정 결과일 뿐 저장되지 않는다. 어휘 중 유일하게 저장
  제약과 짝이 아니라서, 값을 늘려도 마이그레이션이 붙지 않는다.

- 순서가 뜻을 가진다 — 먼저 걸리는 것이 더 근본적인 이유다. 노드가 안 붙었으면 허브 상태를
  물어봐야 소용이 없다.
"""

from enum import StrEnum


class CommandUnreachableReason(StrEnum):
    AIRCON_NOT_FOUND = "aircon_not_found"  # 그런 에어컨이 없거나 남의 매장 것이다
    AIRCON_INACTIVE = "aircon_inactive"  # 철거·점검 중이라 가동 대상이 아니다
    IR_NODE_NOT_PAIRED = "ir_node_not_paired"  # 에어컨은 있는데 IR 노드가 아직 안 붙었다
    IR_NODE_UNREACHABLE = "ir_node_unreachable"  # 노드가 응답을 끊었다
    HUB_UNREACHABLE = "hub_unreachable"  # 허브가 죽어 명령이 나갈 길이 없다
