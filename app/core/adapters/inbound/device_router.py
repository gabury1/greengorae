"""디바이스(허브/노드) 제어 HTTP 인바운드 어댑터."""

from fastapi import APIRouter, Depends

from app.common.dependencies import (
    get_required_api_key_verifier,
    get_command_service,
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
from app.core.domain.services import CommandService

device_router = APIRouter(prefix="/devices", tags=["devices"])


# 쓰기 계열 엔드포인트: dependencies=[Depends(get_required_api_key_verifier)]로 라우트 진입 전 인증.
# 반환값을 안 쓰는 순수 사이드이펙트 의존성이라 함수 인자가 아닌 데코레이터 레벨에 건다.
#
# NOTICE **fail-closed 쪽을 쓴다**(2026-08-04). 전에는 `get_api_key_verifier`(선택적)라
# `TEMPIO_API_KEY` 가 비어 있으면 인증 없이 통과했다 — 여기 라우트들은 허브·노드 리셋처럼
# 되돌릴 수 없는 물리 동작을 내므로 "키를 안 넣었다"는 통과할 이유가 아니라 설정 오류다.
# 대가는 키 없는 로컬에서 이 일곱이 500(AUTH_CONFIG_NOT_READY)이 되는 것이고, 그게 의도다.
# 재는 그물: `tests/unit/test_device_router_api_key_gate.py`.
@device_router.post("/hubs/{hub_id}/command", dependencies=[Depends(get_required_api_key_verifier)])
async def send_command(
    hub_id: str,
    commands: list,
    command_service: CommandService = Depends(get_command_service),
):
    # hub_id는 UUID·MAC 둘 다 허용 — 발행용 MAC 해석은 send_command가 소유한다.
    # (한때 이 엔드포인트만 해석을 안 태워 UUID로 부르면 명령이 조용히 유실됐다.)
    await command_service.send_command(hub_id, commands)
    return success()


@device_router.post("/hubs/{hub_id}/status", dependencies=[Depends(get_required_api_key_verifier)])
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
    command_service: CommandService = Depends(get_command_service),
):
    return success(command_service.get_command_logs(hub_id, limit))


@device_router.post("/hubs/{hub_id}/test", dependencies=[Depends(get_required_api_key_verifier)])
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
    "/hubs/{hub_id}/nodes/{mac_address}/set-protocol", dependencies=[Depends(get_required_api_key_verifier)]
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
    "/hubs/{hub_id}/nodes/{mac_address}/set-interval", dependencies=[Depends(get_required_api_key_verifier)]
)
async def set_interval(
    hub_id: str,
    mac_address: str,
    req: SetIntervalRequest,
    usecase: SetIntervalUsecase = Depends(get_set_interval_usecase),
):
    result = await usecase.execute(hub_id, mac_address, req.interval_sec)
    return success(result)


@device_router.post(
    "/hubs/{hub_id}/nodes/{mac_address}/reset", dependencies=[Depends(get_required_api_key_verifier)]
)
async def reset_node(
    hub_id: str,
    mac_address: str,
    usecase: ResetNodeUsecase = Depends(get_reset_node_usecase),
):
    result = await usecase.execute(hub_id, mac_address)
    return success(result)


@device_router.post("/hubs/{hub_id}/reset", dependencies=[Depends(get_required_api_key_verifier)])
async def reset_hub(hub_id: str, usecase: ResetHubUsecase = Depends(get_reset_hub_usecase)):
    result = await usecase.execute(hub_id)
    return success(result)
