"""장치 E2E 테스트 유스케이스."""

from app.core.application.device.command_audit import emit_command_audit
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

    async def execute(self, admin: DashboardSession, hub_id: str, target: str, led: bool = False):
        """TEST 명령을 전송한다. led=True이면 노드 LED가 깜빡인다."""
        # 1. payload.led: 육안 확인용 신호. 현장에서 "어느 노드가 응답했나"를 눈으로 짚으려는 옵션.
        cmd = Command(target=target, type="TEST", payload={"led": led})
        # 2. 리스트로 감싸 전송 — send_command는 배치(다건) 계약이라 단건도 [cmd]로 넘긴다.
        await self.command_service.send_command(hub_id, [cmd])
        # 3. 감사 — cmd_id 는 발행 뒤에야 채번돼 있다.
        emit_command_audit(
            event="node_test_commanded",
            message="노드 통신 테스트 명령",
            admin=admin,
            hub_id=hub_id,
            cmd_id=cmd.cmd_id,
            node_mac=target,
        )
        return cmd
