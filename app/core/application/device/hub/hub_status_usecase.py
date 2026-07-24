"""허브 상태 조회 유스케이스."""

from app.core.ports.contracts.command import Command
from app.core.domain.services import CommandService


class HubStatusUsecase:
    """허브 상태 조회 유스케이스. HUB_STATUS 명령을 발행하여 허브의 현재 상태를 요청한다."""

    def __init__(self, command_service: CommandService):
        self.command_service = command_service

    async def execute(self, hub_id: str):
        """허브에 HUB_STATUS 명령을 전송한다."""
        # target=""·payload={}: 상태 조회는 특정 에어컨/노드를 겨냥하지 않는 허브 전역 질의라
        # 대상과 페이로드가 비어 있음(단순 "지금 상태 보고해" 신호).
        await self.command_service.send_command(
            hub_id,
            [
                Command(
                    target="",
                    type="HUB_STATUS",
                    payload={},
                )
            ],
        )
