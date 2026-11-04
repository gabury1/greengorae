"""application · Result — 장비 명령 한 건이 접수됐다는 사실이 채널로 나가는 모양."""

from pydantic import BaseModel, ConfigDict

from app.core.domain.models.device.device_command import DeviceCommand


class CommandIssuedResult(BaseModel):
    """명령을 기록하고 제어 워커에게 넘겼다는 사실(접수됨).

    "장비가 그렇게 됐다" 가 아니다 — 발행은 제어 워커가 하고 결과는 ACK 로 따로 온다
    (`CommandAckService.process_ack`). `cmd_id` 가 그 둘을 잇는 열쇠다. 실어 나르는 것이 하나뿐이어도
    값이 있는 이유다.

    NOTE 필드 이름을 바꾸지 마라. 대시보드가 `tempioFetch<{ cmd_id: number }>` 로 받는다.
    """

    # 응답 본문 그 자체다.
    model_config = ConfigDict(frozen=True)

    cmd_id: int  # 명령 번호(1~65535 순환). 기록할 때 정해져 늘 있다. ACK 가 이 값으로 돌아온다

    @classmethod
    def of(cls, command: DeviceCommand) -> "CommandIssuedResult":
        """기록된 명령 행에서 응답 결과를 만든다."""
        return cls(cmd_id=command.cmd_id)
