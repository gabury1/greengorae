"""device 계열 usecase 공용 — 허브 경유 커맨드 발행 조립 헬퍼.

허브 식별자 해석 규칙은 도메인이 소유한다(`HubService.resolve_mac`). 여기 남은 것은
"해석 → 발행 → 추적키 반환"이라는 응용 조립뿐이다.

TODO(계약 강화): 이 헬퍼가 존재한다는 것 자체가 `CommandService.send_command`의 계약이
  약하다는 신호다(그쪽 FIXME 참조). send_command가 MAC만 받도록 계약을 강제하면
  "발행 전에 resolve를 잊지 말자"는 규율이 필요 없어지고, 이 헬퍼는 cmd_id 반환만
  남는 얇은 조립이 된다.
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
