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
from app.core.application.device import ResetHubUsecase, ResetNodeUsecase, SetIntervalUsecase, SetProtocolUsecase
from app.core.domain.services import CommandService, ReportService

device_router = APIRouter(prefix="/devices", tags=["devices"])


@device_router.get("/reports")
def report_history(report_svc: ReportService = Depends(get_report_service)):
    return success(report_svc.get_history())


@device_router.post("/hubs/{hub_id}/command", dependencies=[Depends(get_api_key_verifier)])
async def send_command(
    hub_id: str,
    commands: list,
    command_svc: CommandService = Depends(get_command_service),
):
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
    limit: int = 50,
    command_svc: CommandService = Depends(get_command_service),
):
    return success(command_svc.get_command_logs(hub_id, limit))


@device_router.post("/hubs/{hub_id}/test", dependencies=[Depends(get_api_key_verifier)])
async def send_test(
    hub_id: str,
    target: str,
    led: bool = False,
    usecase: TestUsecase = Depends(get_test_usecase),
):
    cmd = await usecase.execute(hub_id, target, led)
    return success({"cmd_id": cmd.cmd_id, "target": target, "led": led})


@device_router.post("/hubs/{hub_id}/nodes/{mac_address}/set-protocol", dependencies=[Depends(get_api_key_verifier)])
async def set_protocol(hub_id: str, mac_address: str, req: SetProtocolRequest, usecase: SetProtocolUsecase = Depends(get_set_protocol_usecase)):
    result = await usecase.execute(hub_id, mac_address, req.protocol)
    return success(result)


@device_router.post("/hubs/{hub_id}/nodes/{mac_address}/set-interval", dependencies=[Depends(get_api_key_verifier)])
async def set_interval(hub_id: str, mac_address: str, req: SetIntervalRequest, usecase: SetIntervalUsecase = Depends(get_set_interval_usecase)):
    result = await usecase.execute(hub_id, mac_address, req.interval_sec)
    return success(result)


@device_router.post("/hubs/{hub_id}/nodes/{mac_address}/reset", dependencies=[Depends(get_api_key_verifier)])
async def reset_node(hub_id: str, mac_address: str, usecase: ResetNodeUsecase = Depends(get_reset_node_usecase)):
    result = await usecase.execute(hub_id, mac_address)
    return success(result)


@device_router.post("/hubs/{hub_id}/reset", dependencies=[Depends(get_api_key_verifier)])
async def reset_hub(hub_id: str, usecase: ResetHubUsecase = Depends(get_reset_hub_usecase)):
    result = await usecase.execute(hub_id)
    return success(result)
