"""domain · Enum — 장비 연결 상태."""

from enum import StrEnum


class DeviceStatus(StrEnum):
    ONLINE = "ONLINE"  # 수신 중 — 임계 안에 보고가 있었다
    OFFLINE = "OFFLINE"  # 보고가 임계를 넘게 끊겼다
    PROVISIONING = "PROVISIONING"  # 등록됐지만 아직 한 번도 보고하지 않았다

    @property
    def can_receive_command(self) -> bool:
        """명령을 받을 수 있는 상태인가.

        `PROVISIONING` 을 포함하는 이유는 갓 붙은 기기가 첫 수신 전까지 그 상태에 머무는데
        **그 사이에도 IR 은 나가기 때문**이다. 여기서 막으면 설치 직후 제어가 안 된다.
        """
        return self in (DeviceStatus.ONLINE, DeviceStatus.PROVISIONING)
