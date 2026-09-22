"""디바이스(허브/노드) 제어 HTTP 인바운드 어댑터."""

from fastapi import APIRouter, Depends, Security

from app.common.dependencies import (
    get_command_service,
    get_dashboard_admin_session,
    get_hub_status_usecase,
    get_reset_hub_usecase,
    get_reset_node_usecase,
    get_set_interval_usecase,
    get_set_protocol_usecase,
    get_test_usecase,
)
from app.common.response import success
from app.core.adapters.inbound.dto.device_request import SetIntervalRequest, SetProtocolRequest
from app.core.application import HubStatusUsecase, TestUsecase
from app.core.application.device import (
    ResetHubUsecase,
    ResetNodeUsecase,
    SetIntervalUsecase,
    SetProtocolUsecase,
)
from app.core.domain.models.device.enums.aircon_protocol import AirconProtocol
from app.core.domain.services import CommandService
from app.core.ports.external.dashboard_auth import DashboardSession

device_router = APIRouter(prefix="/devices", tags=["devices"])


# NOTE **자격은 대시보드 관리자 세션이다.** 되돌릴 수 없는 동작(허브·노드 리셋)에는
# 누가 눌렀는지가 남아야 하는데, 전역 API 키 한 개로는 그 식별이 안 된다. 이 경로의
# 유일한 호출자가 대시보드인 것은 실측으로 확인했다(펌웨어 소스에 `/devices` 문자열
# 0건, 허브는 MQTT 로만 말한다). 프론트는 이미 모든 요청에 Bearer 를 싣는다(`tempioFetch`).
#
# `Security(...)` 를 쓰는 이유는 `dashboard_router` 와 같다 — OpenAPI 에 보안 요구가
# 선언되어 Swagger 에 자물쇠가 붙는다. 재는 그물: `tests/unit/test_device_router_auth_gate.py`.
@device_router.get("/protocols")
def supported_protocols(
    _admin: DashboardSession = Security(get_dashboard_admin_session),
):
    """허브가 알아듣는 IR 프로토콜 이름 목록.

    화면의 SET_PROTOCOL 드롭다운이 이걸 소스로 쓴다. **정본에서 바로 낸다** —
    여기서 목록을 다시 나열하면 `AirconProtocol` 에 하나를 더할 때 이 자리가 안 따라오고,
    그러면 서버는 지원하는데 화면에서는 고를 수 없는 프로토콜이 생긴다(백로그 L).

    `decode_type` 은 싣지 않는다 — 펌웨어(`handleSetProtocol`)와의 약속이지 화면이 알
    값이 아니다. 대시보드는 `string[]` 로 받는다.
    """
    # 선언 순서가 곧 드롭다운 순서다.
    return success([protocol.value for protocol in AirconProtocol])


@device_router.post("/hubs/{hub_id}/command")
async def send_command(
    hub_id: str,
    commands: list,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    command_service: CommandService = Depends(get_command_service),
):
    # hub_id는 UUID·MAC 둘 다 허용 — 발행용 MAC 해석은 send_command가 소유한다.
    # (이 해석을 건너뛰면 UUID로 부른 요청의 명령이 조용히 유실된다.)
    await command_service.send_command(hub_id, commands)
    return success()


@device_router.post("/hubs/{hub_id}/status")
async def request_hub_status(
    hub_id: str,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: HubStatusUsecase = Depends(get_hub_status_usecase),
):
    await usecase.execute(admin, hub_id)
    return success()


@device_router.get("/hubs/{hub_id}/commands")
def command_history(
    hub_id: str,
    limit: int = 50,  # 조회 상한 기본값. 무한 로그 반환을 막는 안전 페이지 크기.
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    command_service: CommandService = Depends(get_command_service),
):
    # 어느 허브에 무슨 명령이 오갔는지는 그 자체로 운영 정보라, 쓰기 경로와 같은
    # 자격(대시보드 관리자 세션)으로 닫는다.
    return success(command_service.get_command_logs(hub_id, limit))


@device_router.post("/hubs/{hub_id}/test")
async def send_test(
    hub_id: str,
    target: str,
    led: bool = False,  # LED 점멸 동반 여부(현장에서 어느 노드가 반응하는지 눈으로 확인용).
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: TestUsecase = Depends(get_test_usecase),
):
    # 에코백 세 키는 유즈케이스가 조립한다 — 라우터는 반환을 그대로 통과시킨다(규율 §3).
    return success(await usecase.execute(admin, hub_id, target, led))


@device_router.post("/hubs/{hub_id}/nodes/{mac_address}/set-protocol")
async def set_protocol(
    hub_id: str,
    mac_address: str,
    req: SetProtocolRequest,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: SetProtocolUsecase = Depends(get_set_protocol_usecase),
):
    result = await usecase.execute(admin, hub_id, mac_address, req.protocol)
    return success(result)


@device_router.post("/hubs/{hub_id}/nodes/{mac_address}/set-interval")
async def set_interval(
    hub_id: str,
    mac_address: str,
    req: SetIntervalRequest,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: SetIntervalUsecase = Depends(get_set_interval_usecase),
):
    result = await usecase.execute(admin, hub_id, mac_address, req.interval_sec)
    return success(result)


@device_router.post("/hubs/{hub_id}/nodes/{mac_address}/reset")
async def reset_node(
    hub_id: str,
    mac_address: str,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: ResetNodeUsecase = Depends(get_reset_node_usecase),
):
    result = await usecase.execute(admin, hub_id, mac_address)
    return success(result)


@device_router.post("/hubs/{hub_id}/reset")
async def reset_hub(
    hub_id: str,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: ResetHubUsecase = Depends(get_reset_hub_usecase),
):
    result = await usecase.execute(admin, hub_id)
    return success(result)
