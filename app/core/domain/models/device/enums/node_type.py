"""domain · Enum — 노드 종류."""

from enum import StrEnum


class NodeType(StrEnum):
    SENSOR_NODE = "SENSOR_NODE"  # 온도를 재서 보고한다
    IR_NODE = "IR_NODE"  # 에어컨으로 IR 을 쏜다
