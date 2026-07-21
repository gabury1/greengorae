"""device 계열 usecase 공용 — 허브 경유 커맨드 발행 조립 헬퍼.

허브 식별자 해석 규칙은 도메인이 소유하고(`HubService.resolve_mac`), 발행 시 해석은
`CommandService.send_command`가 계약으로 강제한다. 그래서 여기 남은 것은
"발행 → 추적키 반환"이라는 얇은 응용 조립뿐이다.

TODO(정리): send_command가 해석을 소유하게 되면서 이 헬퍼의 `hub_service` 인자와
  내부 resolve 호출은 중복이 됐다(멱등이라 무해). 인자를 걷어내고 호출부 4곳
  (reset_node·set_interval·set_protocol·reset_hub)을 함께 정리할 것.
"""

from app.core.domain.models.device import Command
from app.core.domain.services.device.command_service import CommandService
from app.core.domain.services.device.hub_service import HubService


async def dispatch_to_hub(
    command_service: CommandService,
    hub_service: HubService,
    hub_id: str,
    cmd: Command,
) -> dict:
    """빌드된 커맨드를 허브 경유로 발행하고 추적용 cmd_id를 반환.

    cluster A(reset_hub·reset_node·set_interval·set_protocol)가 공유하던
    "식별자 해석 → send_command → return {cmd_id}" 꼬리를 한 곳으로 합류.
    허브는 자기 MAC 토픽만 구독하므로 발행 전 반드시 UUID→MAC 해석을 거쳐야 명령이 도달한다.
    """
    hub_mac = hub_service.resolve_mac(hub_id)
    await command_service.send_command(hub_mac, [cmd])
    # 추적용 cmd_id 반환 (send_command가 cmd에 채번) — 비동기라 응답 대신 추적키만 돌려줌
    return {"cmd_id": cmd.cmd_id}
