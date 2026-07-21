"""device 계열 usecase 공용 — hub 식별자 해석 + 허브 경유 커맨드 발행 헬퍼."""

from uuid import UUID

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device import Command
from app.core.domain.services.device.command_service import CommandService
from app.core.domain.services.device.hub_service import HubService


def resolve_hub_mac(hub_service: HubService, hub_id: str) -> str:
    """UUID면 DB 조회로 MAC 변환, UUID 아니면 MAC으로 간주해 그대로 반환."""
    # UUID 파싱 성공/실패를 형식 판별기로 사용 — 실패(ValueError)면 MAC 형식 문자열로 취급해
    # DB 조회 없이 그대로 통과시킨다(허브가 이미 MAC을 보낸 경로 지원).
    try:
        hub_uuid = UUID(hub_id)
    except ValueError:
        return hub_id  # 이미 MAC 형식
    hub = hub_service.get_by_id(hub_uuid)
    if hub is None:
        # 유효한 UUID지만 매핑 없음 = 도메인 에러로 승격(호출측 유스케이스가 일관된 에러 처리).
        raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
    return hub.mac_address


async def dispatch_to_hub(
    command_service: CommandService,
    hub_service: HubService,
    hub_id: str,
    cmd: Command,
) -> dict:
    """빌드된 커맨드를 허브 경유로 발행하고 추적용 cmd_id를 반환.

    cluster A(reset_hub·reset_node·set_interval·set_protocol)가 공유하던
    "resolve_hub_mac → send_command → return {cmd_id}" 꼬리를 한 곳으로 합류.
    허브는 자기 MAC 토픽만 구독하므로 발행 전 반드시 UUID→MAC 변환해야 명령이 도달한다.
    """
    hub_mac = resolve_hub_mac(hub_service, hub_id)
    await command_service.send_command(hub_mac, [cmd])
    # 추적용 cmd_id 반환 (send_command가 cmd에 채번) — 비동기라 응답 대신 추적키만 돌려줌
    return {"cmd_id": cmd.cmd_id}
