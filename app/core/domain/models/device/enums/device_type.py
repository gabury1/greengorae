"""domain · Enum — 기기 종류."""

from enum import StrEnum


class DeviceType(StrEnum):
    HUB = "HUB"  # 매장의 관문 — 노드를 물고 서버와 말한다
    SENSOR_NODE = "SENSOR_NODE"  # 온도를 재서 보고한다
    IR_NODE = "IR_NODE"  # 에어컨으로 IR 을 쏜다
