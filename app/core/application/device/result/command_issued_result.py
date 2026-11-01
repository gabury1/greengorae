"""application · Result — 장비 명령 한 건이 발행됐다는 사실이 채널로 나가는 모양."""

from pydantic import BaseModel, ConfigDict

from app.core.ports.contracts.command import Command


class CommandIssuedResult(BaseModel):
    """명령을 허브로 내보냈다는 사실.

    "장비가 그렇게 됐다" 가 아니다 — 발행은 비동기라 결과는 ACK 로 따로 오고
    (`CommandAckService.process_ack`), `cmd_id` 가 그 둘을 잇는 유일한 열쇠다. 실어 나르는
    것이 하나뿐이어도 값이 있는 이유다.

    NOTE 필드 이름을 바꾸지 마라. 대시보드가 `tempioFetch<{ cmd_id: number }>` 로 받는다.
    """

    # 응답 본문 그 자체다.
    model_config = ConfigDict(frozen=True)

    cmd_id: int  # 채번된 명령 식별자(1~65535 순환). ACK 가 이 값으로 돌아온다

    @classmethod
    def of(cls, command: Command) -> "CommandIssuedResult":
        """발행된 명령에서 결과를 세운다.

        NOTE **발행 뒤에 불러야 한다.** 채번이 `CommandService.send_command` 안에서
        일어나므로 그 전에는 `cmd_id` 가 `0`(미채번 센티널)이다.
        """
        return cls(cmd_id=command.cmd_id)
