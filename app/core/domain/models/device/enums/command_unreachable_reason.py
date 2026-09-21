"""domain · Enum — 명령이 못 나가는 이유."""

from enum import StrEnum


class CommandUnreachableReason(StrEnum):
    AIRCON_NOT_FOUND = "aircon_not_found"  # 그런 에어컨이 없거나 남의 매장 것이다
    AIRCON_INACTIVE = "aircon_inactive"  # 철거·점검 중이라 가동 대상이 아니다
    IR_NODE_NOT_PAIRED = "ir_node_not_paired"  # 에어컨은 있는데 IR 노드가 아직 안 붙었다
    IR_NODE_UNREACHABLE = "ir_node_unreachable"  # 노드가 응답을 끊었다
    HUB_UNREACHABLE = "hub_unreachable"  # 허브가 죽어 명령이 나갈 길이 없다
