"""application · Usecase — 허브에게 지금 상태를 보고하라고 요청한다.

HUB_STATUS 명령을 발행해 허브의 현재 상태를 요청한다. 규칙을 짓지 않고 명령 발행과 감사만
조율한다.

- `CommandService` 로 명령을 발행하고(`cmd_id` 채번), 감사를 남긴다.
- 맡길 도메인 서비스가 없다 — 규칙을 짓지 않는다.
- 트랜잭션을 열지 않는다.
- 응답은 이 흐름이 아니라 MQTT 리포트로 별도 경로에 올라온다 — 여기서 기다릴 대상이 없다.
"""

from app.core.application.device.command_audit import emit_command_audit
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.ports.contracts.command import Command
from app.core.domain.services import CommandService


class HubStatusUsecase:
    """허브 상태 조회 유즈케이스.

    NOTE **부르는 데가 없다.** 대시보드 레포에 이 경로를 치는 코드도, 브라우저가 지나갈
    Next 프록시 route(`app/api/devices/…`)도 없다(2026-08-04 전수). 프로덕션 호출도 최근
    11일 0건. 근거와 다시 재는 법은 `adapters/inbound/device_router.py` docstring 에 있다.
    """

    def __init__(self, command_service: CommandService):
        self.command_service = command_service

    async def execute(self, admin: DashboardSession, hub_id: str) -> None:
        """허브에게 지금 상태를 보고하라고 요청한다.

        1. 허브 전역 질의를 세운다 — 대상과 페이로드가 비어 있다.
        2. 허브로 발행한다. 여기서 `cmd_id` 가 채번된다.
        3. 감사로 남긴다 — 읽기 성격이지만 허브에 실제로 명령이 나간다.

        **돌려줄 것이 없다.** 상태는 이 응답이 아니라 MQTT 리포트로 따로 올라온다 —
        발행과 수신이 다른 경로라 여기서 기다릴 대상이 없다.

        Args:
            admin: 요청하는 관리자. `member_id` 가 감사에 실린다.
            hub_id: 허브 식별자. UUID·MAC 둘 다 받는다.
        """
        # 1 상태 조회는 특정 에어컨·노드를 겨냥하지 않는 허브 전역 질의라 대상과
        #   페이로드가 비어 있다. **명령을 변수에 담는다** — cmd_id 가 발행 중에
        #   채번되므로 그 뒤에 읽어야 한다.
        cmd = Command(target="", type="HUB_STATUS", payload={})

        # 2 발행.
        await self.command_service.send_command(hub_id, [cmd])

        # 3 감사 — 읽기 성격이지만 허브에 실제로 명령이 나가므로 남긴다(노드 지정 없음).
        emit_command_audit(
            event="hub_status_commanded",
            message="허브 상태 보고 요청",
            admin=admin,
            hub_id=hub_id,
            cmd_id=cmd.cmd_id,
        )
