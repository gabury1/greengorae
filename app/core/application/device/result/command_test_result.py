"""application · Result — 통신 테스트 명령이 나갔다는 사실이 채널로 나가는 모양."""

from pydantic import BaseModel, ConfigDict

from app.core.ports.contracts.command import Command


class CommandTestResult(BaseModel):
    """테스트 명령을 허브로 내보냈다는 사실과, 무엇을 겨냥했는지의 에코백.

    `CommandIssuedResult` 와 가르는 것은 **에코백 둘**이다. 현장에서 이 경로를 치는
    사람은 "어느 노드에" "LED 를 켜서" 보냈는지를 응답으로 다시 확인한다 — 요청이
    쿼리 파라미터라 되짚을 본문이 없기 때문이다.

    NOTE 이 세 키는 전에 라우터가 직접 조립하던 것이다. 라우터가 응답을 만들면
       유즈케이스의 반환이 계약을 말하지 않게 되고(규율 §3), 실제로 `TestUsecase` 는
       `Command` 엔티티를 그대로 돌려주고 있었다.
    """

    # 응답 본문 그 자체다 — 라우터가 이 타입을 그대로 통과시킨다.
    model_config = ConfigDict(frozen=True)

    cmd_id: int  # 채번된 명령 식별자. ACK 가 이 값으로 돌아온다
    target: str  # 겨냥한 노드 MAC. 요청이 쿼리 파라미터라 되짚을 본문이 없어 실어 준다
    led: bool  # LED 점멸을 동반했는가. 현장에서 눈으로 짚는 신호

    @classmethod
    def of(cls, command: Command, *, target: str, led: bool) -> "CommandTestResult":
        """발행된 명령과 요청 값에서 결과를 세운다.

        NOTE **발행 뒤에 불러야 한다** — 채번이 `CommandService.send_command` 안에서
           일어나므로 그 전에는 `cmd_id` 가 `0`(미채번 센티널)이다.
        """
        return cls(cmd_id=command.cmd_id, target=target, led=led)
