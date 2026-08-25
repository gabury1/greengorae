"""application · Usecase — 허브를 하드 리셋하는 명령을 발행한다.

매장 하나의 장비 전체가 잠깐 끊기는 되돌릴 수 없는 명령이라 행위자를 반드시 남긴다.

- `HubService` 로 식별자를 MAC 으로 해석하고, `NodeConfigService` 로 리셋 명령을 빌드해
  `CommandService` 로 발행한 뒤 감사를 남긴다.
- 리셋 명령의 어휘는 `NodeConfigService` 가 진다 — 여기서 규칙을 짓지 않는다.
- 트랜잭션을 열지 않는다.
"""

from app.core.application.device.command_audit import emit_command_audit
from app.core.application.device.result.command_issued_result import CommandIssuedResult
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.services.device.node_config_service import NodeConfigService
from app.core.domain.services.device.command_service import CommandService
from app.core.domain.services.device.hub_service import HubService


class ResetHubUsecase:
    """허브 하드 리셋 유즈케이스.

    매장 하나의 장비 전체가 잠깐 끊기는 명령이다. 노드 리셋과 같은 이유로 행위자를 남긴다.

    NOTE **부르는 데가 없다.** 대시보드 레포에 이 경로를 치는 코드도, 브라우저가 지나갈
    Next 프록시 route(`app/api/devices/…`)도 없다(2026-08-04 전수). 프로덕션 호출도 최근
    11일 0건. 근거와 다시 재는 법은 `adapters/inbound/device_router.py` docstring 에 있다.
    """

    def __init__(
        self,
        command_service: CommandService,
        hub_service: HubService,
        node_config_service: NodeConfigService,
    ):
        self.command_service = command_service
        self.hub_service = hub_service
        self.node_config_service = node_config_service

    async def execute(self, admin: DashboardSession, hub_id: str) -> CommandIssuedResult:
        """허브를 하드 리셋하는 명령을 발행한다.

        1. 식별자를 MAC 으로 해석한다 — 명령 target 과 MQTT 토픽 둘 다 MAC 기준이다.
        2. 리셋 명령을 빌드한다(`NodeConfigService`).
        3. 허브로 발행한다. 여기서 `cmd_id` 가 채번된다.
        4. **해석된 MAC** 으로 감사를 남긴다.

        매장 하나의 장비 전체가 잠깐 끊기는 명령이라 행위자를 반드시 남긴다.

        Args:
            admin: 명령하는 관리자. `member_id` 가 감사에 실린다.
            hub_id: 허브 식별자. UUID·MAC 둘 다 받는다.

        Returns:
            발행된 명령의 `cmd_id`.
        """
        # 1 커맨드 target·MQTT 토픽 둘 다 MAC 기준 — build_hub_reset 도 MAC 을 받으므로
        #   먼저 해석한다.
        hub_mac = self.hub_service.resolve_mac(hub_id)

        # 2 빌드 — 어휘의 정본은 도메인 서비스가 진다.
        cmd = self.node_config_service.build_hub_reset(hub_mac)

        # 3 발행. 위에서 이미 해석한 MAC 을 그대로 넘긴다(재해석은 no-op).
        await self.command_service.send_command(hub_mac, [cmd])

        # 4 감사 — 허브는 **해석된 MAC** 으로 남긴다. 호출자가 UUID 로 불렀어도 실제로
        #   명령이 간 주소가 그것이라, 나중에 MQTT 로그와 맞춰볼 때 같은 키여야 한다.
        emit_command_audit(
            event="hub_reset_commanded",
            message="허브 리셋 명령",
            admin=admin,
            hub_id=hub_mac,
            cmd_id=cmd.cmd_id,
        )
        return CommandIssuedResult.of(cmd)
