"""device 계열 usecase 공용 — 허브 경유 커맨드 발행 조립 헬퍼.

허브 식별자 해석 규칙은 도메인이 소유하고(`HubService.resolve_mac`), 발행 시 해석은
`CommandService.send_command`가 계약으로 강제한다. 그래서 여기 남은 것은
"발행 → 추적키 반환"이라는 얇은 응용 조립뿐이다.

"""

from app.core.domain.models.device import Command
from app.core.domain.services.device.command_service import CommandService


async def dispatch_to_hub(
    command_service: CommandService,
    hub_id: str,
    cmd: Command,
) -> dict:
    """빌드된 커맨드를 허브 경유로 발행하고 추적용 cmd_id를 반환.

    cluster A(reset_hub·reset_node·set_interval·set_protocol)가 공유하던
    "send_command → return {cmd_id}" 꼬리를 한 곳으로 합류.
    허브 식별자 해석은 send_command 계약이 책임지므로 여기서는 그대로 넘긴다.
    """
    await command_service.send_command(hub_id, [cmd])
    # 추적용 cmd_id 반환 (send_command가 cmd에 채번) — 비동기라 응답 대신 추적키만 돌려줌
    return {"cmd_id": cmd.cmd_id}
