from fastapi import APIRouter, Depends

from core.ports.models import Command
from core.domain.services import SensorService
from common.dependencies import get_service, get_api_key_verifier
from common.response import success

router = APIRouter(prefix="/api")


@router.get("/reports")
def report_history(service: SensorService = Depends(get_service)):
    return success([r.model_dump() for r in service.get_history()])


@router.post("/hub/{hub_id}/command", dependencies=[Depends(get_api_key_verifier)])
async def send_command(
    hub_id: str,
    commands: list[Command],
    service: SensorService = Depends(get_service),
):
    await service.send_command(hub_id, commands)
    return success()


@router.post("/hub/{hub_id}/status", dependencies=[Depends(get_api_key_verifier)])
async def request_hub_status(
    hub_id: str,
    service: SensorService = Depends(get_service),
):
    await service.send_command(hub_id, [Command(target="", type="HUB_STATUS", payload={})])
    return success()


@router.get("/hub/{hub_id}/commands")
def command_history(
    hub_id: str,
    limit: int = 50,
    service: SensorService = Depends(get_service),
):
    return success([log.model_dump() for log in service.get_command_logs(hub_id, limit)])


@router.post("/hub/{hub_id}/test", dependencies=[Depends(get_api_key_verifier)])
async def send_test(
    hub_id: str,
    target: str,
    led: bool = False,
    service: SensorService = Depends(get_service),
):
    cmd = Command(target=target, type="TEST", payload={"led": led})
    await service.send_command(hub_id, [cmd])
    return success({"cmd_id": cmd.cmd_id, "target": target, "led": led})
