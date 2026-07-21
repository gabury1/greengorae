"""디바이스(허브/노드) 제어 HTTP 인바운드 어댑터."""

from fastapi import APIRouter, Depends

from app.common.dependencies import (
    get_api_key_verifier,
    get_command_service,
    get_hub_status_usecase,
    get_report_service,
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
from app.core.domain.services import CommandService, ReportService

device_router = APIRouter(prefix="/devices", tags=["devices"])


@device_router.get("/reports")
def report_history(report_svc: ReportService = Depends(get_report_service)):
    return success(report_svc.get_history())


# 쓰기 계열 엔드포인트: dependencies=[Depends(get_api_key_verifier)]로 라우트 진입 전 인증.
# 반환값을 안 쓰는 순수 사이드이펙트 의존성이라 함수 인자가 아닌 데코레이터 레벨에 건다.
@device_router.post("/hubs/{hub_id}/command", dependencies=[Depends(get_api_key_verifier)])
async def send_command(
    hub_id: str,
    commands: list,
    command_svc: CommandService = Depends(get_command_service),
):
    # FIXME(허브 식별자 계약): 이 엔드포인트만 허브 식별자 해석(HubService.resolve_mac)을 태우지 않는다.
    #   형제 엔드포인트(/hubs/{hub_id}/status·/test)는 유스케이스가 UUID→MAC 변환을
    #   태우므로 UUID를 받아준다. 여기만 경로 파라미터를 그대로 넘기므로 UUID가 오면
    #   허브가 구독하지 않는 토픽으로 발행돼 명령이 조용히 유실된다(예외도 안 난다).
    #   지금 안 터지는 이유: raw 명령 발행(E2E 확인용) 엔드포인트라 호출자가 MAC을 보낸다.
    #   같은 `{hub_id}` 경로인데 형제와 동작이 다른 상태 자체가 결함이다.
    #   근본 원인은 CommandService.send_command의 파라미터 계약(그쪽 FIXME 참조).
    await command_svc.send_command(hub_id, commands)
    return success()


@device_router.post("/hubs/{hub_id}/status", dependencies=[Depends(get_api_key_verifier)])
async def request_hub_status(
    hub_id: str,
    usecase: HubStatusUsecase = Depends(get_hub_status_usecase),
):
    await usecase.execute(hub_id)
    return success()


@device_router.get("/hubs/{hub_id}/commands")
def command_history(
    hub_id: str,
    limit: int = 50,  # 조회 상한 기본값. 무한 로그 반환을 막는 안전 페이지 크기.
    command_svc: CommandService = Depends(get_command_service),
):
    return success(command_svc.get_command_logs(hub_id, limit))


@device_router.post("/hubs/{hub_id}/test", dependencies=[Depends(get_api_key_verifier)])
async def send_test(
    hub_id: str,
    target: str,
    led: bool = False,  # LED 점멸 동반 여부(현장에서 어느 노드가 반응하는지 눈으로 확인용).
    usecase: TestUsecase = Depends(get_test_usecase),
):
    cmd = await usecase.execute(hub_id, target, led)
    # 발행된 명령 식별자(cmd_id)를 에코백해 호출자가 이후 결과를 추적할 수 있게 한다.
    return success({"cmd_id": cmd.cmd_id, "target": target, "led": led})


@device_router.post(
    "/hubs/{hub_id}/nodes/{mac_address}/set-protocol", dependencies=[Depends(get_api_key_verifier)]
)
async def set_protocol(
    hub_id: str,
    mac_address: str,
    req: SetProtocolRequest,
    usecase: SetProtocolUsecase = Depends(get_set_protocol_usecase),
):
    result = await usecase.execute(hub_id, mac_address, req.protocol)
    return success(result)


@device_router.post(
    "/hubs/{hub_id}/nodes/{mac_address}/set-interval", dependencies=[Depends(get_api_key_verifier)]
)
async def set_interval(
    hub_id: str,
    mac_address: str,
    req: SetIntervalRequest,
    usecase: SetIntervalUsecase = Depends(get_set_interval_usecase),
):
    result = await usecase.execute(hub_id, mac_address, req.interval_sec)
    return success(result)


@device_router.post("/hubs/{hub_id}/nodes/{mac_address}/reset", dependencies=[Depends(get_api_key_verifier)])
async def reset_node(
    hub_id: str,
    mac_address: str,
    usecase: ResetNodeUsecase = Depends(get_reset_node_usecase),
):
    result = await usecase.execute(hub_id, mac_address)
    return success(result)


@device_router.post("/hubs/{hub_id}/reset", dependencies=[Depends(get_api_key_verifier)])
async def reset_hub(hub_id: str, usecase: ResetHubUsecase = Depends(get_reset_hub_usecase)):
    result = await usecase.execute(hub_id)
    return success(result)
