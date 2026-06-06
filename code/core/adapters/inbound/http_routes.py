from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from core.domain.services import ReportService, CommandService
from common.dependencies import get_report_service, get_command_service

templates = Jinja2Templates(
    directory=str(Path(__file__).resolve().parent.parent.parent.parent / "common" / "templates")
)

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def dashboard(
    request: Request,
    report_svc: ReportService = Depends(get_report_service),
    command_svc: CommandService = Depends(get_command_service),
):
    hub = report_svc.get_latest_hub()
    sensors = report_svc.get_latest_sensors()
    history = report_svc.get_history(30)
    hub_id = hub.hub_id if hub else ""
    cmd_logs = command_svc.get_command_logs(hub_id, 20) if hub_id else []
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        context={
            "hub": hub,
            "hub_id": hub_id,
            "sensors": sensors,
            "sensor_history": [r.model_dump() for r in history],
            "command_logs": [log.model_dump() for log in cmd_logs],
        },
    )
