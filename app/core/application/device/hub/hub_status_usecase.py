"""허브 상태 조회 유스케이스."""

from app.core.application.device.command_audit import emit_command_audit
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.ports.contracts.command import Command
from app.core.domain.services import CommandService


class HubStatusUsecase:
    """허브 상태 조회 유스케이스. HUB_STATUS 명령을 발행하여 허브의 현재 상태를 요청한다.

    NOTE **이 경로는 프로덕션 호출 0건이다**(2026-08-04 측정, 최근 11일). 근거·측정 범위와
    다시 재는 명령은 `adapters/inbound/device_router.py` 파일 docstring 에 한 벌로 있다.
    안 밟힌다고 죽은 것은 아니다 — 대시보드 레포에는 부르는 코드가 실재한다.
    """

    def __init__(self, command_service: CommandService):
        self.command_service = command_service

    async def execute(self, admin: DashboardSession, hub_id: str):
        """허브에 HUB_STATUS 명령을 전송한다."""
        # 1. target=""·payload={}: 상태 조회는 특정 에어컨/노드를 겨냥하지 않는 허브 전역 질의라
        #    대상과 페이로드가 비어 있음(단순 "지금 상태 보고해" 신호).
        #    **명령을 변수에 담는다** — cmd_id 가 발행 중에 채번되므로 그 뒤에 읽어야 한다.
        cmd = Command(target="", type="HUB_STATUS", payload={})
        # 2. 발행.
        await self.command_service.send_command(hub_id, [cmd])
        # 3. 감사 — 읽기 성격이지만 허브에 실제로 명령이 나가므로 남긴다(노드 지정 없음).
        emit_command_audit(
            event="hub_status_commanded",
            message="허브 상태 보고 요청",
            admin=admin,
            hub_id=hub_id,
            cmd_id=cmd.cmd_id,
        )
