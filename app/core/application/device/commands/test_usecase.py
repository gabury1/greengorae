"""application · Usecase — 장치 E2E 테스트를 실행한다."""

from app.core.application.device.command_audit import emit_command_audit
from app.core.application.device.result.command_test_result import CommandTestResult
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.ports.contracts.command import Command
from app.core.domain.services import CommandService


class TestUsecase:
    """E2E 테스트 유스케이스. 대상 노드에 TEST 명령을 보내 통신 경로를 검증한다.

    NOTE **부르는 데가 없다.** 대시보드 레포에 이 경로를 치는 코드도, 브라우저가 지나갈
    Next 프록시 route(`app/api/devices/…`)도 없다(2026-08-04 전수). 프로덕션 호출도 최근
    11일 0건. 근거와 다시 재는 법은 `adapters/inbound/device_router.py` docstring 에 있다.
    """

    def __init__(self, command_service: CommandService):
        self.command_service = command_service

    async def execute(
        self, admin: DashboardSession, hub_id: str, target: str, led: bool = False
    ) -> CommandTestResult:
        """통신 경로를 확인하는 TEST 명령을 노드로 발행한다.

        1. 명령을 세운다 — `led` 는 육안 확인용 신호라 페이로드로 실린다.
        2. 허브로 발행한다. 단건도 리스트로 감싼다(`send_command` 는 배치 계약).
        3. 누가 무엇에 보냈는지 감사로 남긴다.
        4. 발행 사실과 겨냥한 값을 화면 계약으로 옮겨 낸다.

        NOTE 대상이 그 허브 것인지 **묻지 않는다.** 형제인 `SetInterval`·`SetProtocol`
           에는 그 문이 있다. 여기 없는 것은 호출 0건이라 손대지 않은 결과이고,
           살릴 때 함께 다는 몫이다([[백로그]] J).

        Args:
            admin: 명령하는 관리자. `member_id` 가 감사에 실린다.
            hub_id: 허브 식별자. UUID·MAC 둘 다 받는다.
            target: 겨냥할 노드 MAC.
            led: 참이면 노드 LED 가 함께 깜빡인다.

        Returns:
            발행된 `cmd_id` 와 겨냥한 값의 에코백. 요청이 쿼리 파라미터라 되짚을
            본문이 없어 되돌려 준다.
        """
        # 1 payload.led 는 육안 확인용 신호 — 현장에서 "어느 노드가 응답했나" 를 눈으로 짚는다.
        cmd = Command(target=target, type="TEST", payload={"led": led})

        # 2 리스트로 감싸 전송 — send_command 는 배치(다건) 계약이라 단건도 [cmd] 로 넘긴다.
        await self.command_service.send_command(hub_id, [cmd])

        # 3 감사 — cmd_id 는 발행 뒤에야 채번돼 있다.
        emit_command_audit(
            event="node_test_commanded",
            message="노드 통신 테스트 명령",
            admin=admin,
            hub_id=hub_id,
            cmd_id=cmd.cmd_id,
            node_mac=target,
        )

        # 4 화면 모양으로 옮긴다 — 전에는 `Command` 엔티티를 그대로 돌려주고
        #   라우터가 세 키를 조립했다(규율 §3).
        return CommandTestResult.of(cmd, target=target, led=led)
