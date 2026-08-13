"""device 도메인 배럴.

NOTE **`DeviceStatus` 는 `Device` 의 상태가 아니다.** 이름이 나란히 서서 그렇게 읽히지만,
그것은 `hubs.status`·`nodes.status` 가 담는 **배치 줄의 생사**(연결 전/수신 중/끊김)이고
`Device` 는 그 컬럼을 아예 갖지 않는다. 물건(`devices`)과 배치(`hubs`/`nodes`)가 다른
줄이라 상태도 다른 줄에 산다 — 대장 쪽의 생애 표시는 `retired_at` 하나뿐이다.
(`DeviceCommand` 도 마찬가지로 `Device` 의 명령이 아니라 허브·노드로 나가는 명령이다.)
"""

from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.device import Device
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums.aircon_status import AirconStatus
from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.domain.models.device.values.mac_address import MacAddress

__all__ = [
    "Aircon",
    "AirconStatus",
    "Device",
    "DeviceCommand",
    "DeviceStatus",
    "DeviceType",
    "Hub",
    "MacAddress",
    "Node",
    "NodeType",
]
