"""domain · Vo — 허브 · 노드 설정 명령 여섯. 종류 · 대상 노드 · 검증된 본문을 안다.

설정 명령은 모두 같은 길로 나간다(`SendDeviceSettingUsecase` → 명령 기록 → 제어 워커). 종류마다
다른 것은 여기 담긴 셋뿐이라, 새 설정은 Vo 하나를 더하는 것으로 끝난다. 허브로 실제로 나가는
모양(wire 명령)은 제어 워커가 기록된 행에서 만든다(`DeviceCommand.to_command`).
"""

from typing import Any, ClassVar, Optional

from pydantic import BaseModel, ConfigDict

from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.enums.command_type import CommandType
from app.core.domain.models.device.node import Node


class DeviceSetting(BaseModel):
    """설정 명령 하나. `node_mac` 이 없으면 허브 자체가 대상이다."""

    model_config = ConfigDict(frozen=True)

    command_type: ClassVar[CommandType]
    node_mac: Optional[str] = None

    def payload(self) -> dict[str, Any]:
        """행에 실을 본문. 값이 허용 범위 밖이면 여기서 거절한다(판정은 정본 엔티티가 진다)."""
        return {}


class SetInterval(DeviceSetting):
    """노드의 센서 보고 주기를 바꾼다. 범위 판정의 정본은 `Node.REPORT_INTERVAL_LIMITS` 다."""

    command_type: ClassVar[CommandType] = CommandType.SET_INTERVAL
    node_mac: str
    interval_sec: int

    def payload(self) -> dict[str, Any]:
        return {"interval_sec": Node.ensure_report_interval(self.interval_sec)}


class SetProtocol(DeviceSetting):
    """노드의 IR 프로토콜을 바꾼다. 지원 목록의 정본은 `Aircon.decode_type_for` 다."""

    command_type: ClassVar[CommandType] = CommandType.SET_PROTOCOL
    node_mac: str
    protocol: str

    def payload(self) -> dict[str, Any]:
        # 이름은 로그 · 추적용이고, 허브가 실제로 쓰는 값은 decode_type 이다.
        return {"protocol": self.protocol, "decode_type": Aircon.decode_type_for(self.protocol)}


class NodeTest(DeviceSetting):
    """노드까지 통신 경로를 확인한다. `led` 면 노드 LED 가 깜빡여 현장에서 눈으로 짚는다."""

    command_type: ClassVar[CommandType] = CommandType.TEST
    node_mac: str
    led: bool = False

    def payload(self) -> dict[str, Any]:
        return {"led": self.led}


class ResetNode(DeviceSetting):
    """노드를 하드 리셋한다. 되돌릴 수 없는 물리 동작이다."""

    command_type: ClassVar[CommandType] = CommandType.NODE_RESET
    node_mac: str


class ResetHub(DeviceSetting):
    """허브를 재시작한다. 매장 하나의 장비 전체가 잠깐 끊긴다."""

    command_type: ClassVar[CommandType] = CommandType.HUB_RESTART


class HubStatus(DeviceSetting):
    """허브에게 지금 상태를 보고하라고 요청한다. 상태는 응답이 아니라 MQTT 보고로 따로 온다."""

    command_type: ClassVar[CommandType] = CommandType.HUB_STATUS
