from fastapi import APIRouter, Depends

from core.domain.services import ReportService, CommandService
from core.application import HubStatusUsecase, TestUsecase
from common.dependencies import get_report_service, get_command_service, get_hub_status_usecase, get_test_usecase, get_api_key_verifier
from common.response import success

router = APIRouter(prefix="/api")


@router.get("/reports")
def report_history(report_svc: ReportService = Depends(get_report_service)):
    return success(report_svc.get_history())


@router.post("/hub/{hub_id}/command", dependencies=[Depends(get_api_key_verifier)])
async def send_command(
    hub_id: str,
    commands: list,
    command_svc: CommandService = Depends(get_command_service),
):
    await command_svc.send_command(hub_id, commands)
    return success()


@router.post("/hub/{hub_id}/status", dependencies=[Depends(get_api_key_verifier)])
async def request_hub_status(
    hub_id: str,
    usecase: HubStatusUsecase = Depends(get_hub_status_usecase),
):
    await usecase.execute(hub_id)
    return success()


@router.get("/hub/{hub_id}/commands")
def command_history(
    hub_id: str,
    limit: int = 50,
    command_svc: CommandService = Depends(get_command_service),
):
    return success(command_svc.get_command_logs(hub_id, limit))


@router.post("/hub/{hub_id}/test", dependencies=[Depends(get_api_key_verifier)])
async def send_test(
    hub_id: str,
    target: str,
    led: bool = False,
    usecase: TestUsecase = Depends(get_test_usecase),
):
    cmd = await usecase.execute(hub_id, target, led)
    return success({"cmd_id": cmd.cmd_id, "target": target, "led": led})
