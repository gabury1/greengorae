"""장치 E2E 테스트 유스케이스."""

from app.core.ports.contracts.command import Command
from app.core.domain.services import CommandService


class TestUsecase:
    """E2E 테스트 유스케이스. 대상 노드에 TEST 명령을 보내 통신 경로를 검증한다."""

    def __init__(self, command_service: CommandService):
        self.command_service = command_service

    async def execute(self, hub_id: str, target: str, led: bool = False):
        """TEST 명령을 전송한다. led=True이면 노드 LED가 깜빡인다."""
        # payload.led: 육안 확인용 신호. 현장에서 "어느 노드가 응답했나"를 눈으로 짚으려는 옵션.
        cmd = Command(target=target, type="TEST", payload={"led": led})
        # 리스트로 감싸 전송 — send_command는 배치(다건) 계약이라 단건도 [cmd]로 넘긴다.
        await self.command_service.send_command(hub_id, [cmd])
        return cmd
