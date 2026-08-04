"""application · Result — 장비 명령 한 건이 발행됐다는 사실이 채널로 나가는 모양."""

from pydantic import BaseModel, ConfigDict

from app.core.ports.contracts.command import Command


class CommandIssuedResult(BaseModel):
    # 응답 본문 그 자체다.
    model_config = ConfigDict(frozen=True)

    """명령을 허브로 내보냈다는 사실.

    **"장비가 그렇게 됐다" 가 아니다.** 발행은 비동기라 결과는 ACK 로 따로 오고
    (`CommandService.process_ack`), `cmd_id` 가 그 둘을 잇는 유일한 열쇠다. 그래서 이
    타입이 실어 나르는 것이 `cmd_id` 하나뿐이어도 값이 있다 — 호출자가 나중에 결과를
    물을 수 있는 표다.

    전에는 `dict` 를 돌려줬다. 키가 하나라도 이름 없는 자료구조는 **명세에서 계약이
    사라지고** 오타·누락이 실행 시점까지 간다(백로그 C-1 이 refresh 재발급에서 세던 것과
    같은 모양).

    NOTE **필드 이름을 바꾸지 마라.** 대시보드가 `tempioFetch<{ cmd_id: number }>` 로 받는다
    (`sendSetInterval`·`sendSetProtocol`). 이름이 곧 외부 계약이다.
    """

    cmd_id: int  # 채번된 명령 식별자(1~65535 순환). ACK 가 이 값으로 돌아온다

    @classmethod
    def of(cls, command: Command) -> "CommandIssuedResult":
        """발행된 명령에서 결과를 세운다.

        NOTE **발행 뒤에 불러야 한다.** 채번이 `CommandService.send_command` 안에서
        일어나므로 그 전에는 `cmd_id` 가 `0`(미채번 센티널)이다.
        """
        return cls(cmd_id=command.cmd_id)
