"""허브 상태 조회 유스케이스."""

from app.core.ports.models import Command
from app.core.domain.services import CommandService
from app.core.domain.services.device.hub_service import HubService
from app.core.application.device.helpers.hub import resolve_hub_mac


class HubStatusUsecase:
    """허브 상태 조회 유스케이스. HUB_STATUS 명령을 발행하여 허브의 현재 상태를 요청한다."""

    def __init__(self, command_service: CommandService, hub_service: HubService):
        self.command_service = command_service
        self.hub_service = hub_service

    async def execute(self, hub_id: str):
        """허브에 HUB_STATUS 명령을 전송한다."""
        # 허브는 자기 MAC 토픽만 구독 — UUID를 raw로 넘기면 명령이 유실되므로 발행 전 MAC으로 해석.
        hub_mac = resolve_hub_mac(self.hub_service, hub_id)
        # target=""·payload={}: 상태 조회는 특정 에어컨/노드를 겨냥하지 않는 허브 전역 질의라
        # 대상과 페이로드가 비어 있음(단순 "지금 상태 보고해" 신호).
        await self.command_service.send_command(
            hub_mac,
            [
                Command(
                    target="",
                    type="HUB_STATUS",
                    payload={},
                )
            ],
        )
