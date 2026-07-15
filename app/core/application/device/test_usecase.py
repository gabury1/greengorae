from app.core.ports.models import Command
from app.core.domain.services import CommandService


class TestUsecase:
    """E2E 테스트 유스케이스. 대상 노드에 TEST 명령을 보내 통신 경로를 검증한다."""

    def __init__(self, command_service: CommandService):
        self.command_service = command_service

    async def execute(self, hub_id: str, target: str, led: bool = False):
        """TEST 명령을 전송한다. led=True이면 노드 LED가 깜빡인다."""
        cmd = Command(target=target, type="TEST", payload={"led": led})
        await self.command_service.send_command(hub_id, [cmd])
        return cmd
