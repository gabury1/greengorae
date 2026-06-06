import hmac

from fastapi import Request, Header

from core.domain.services import ReportService, CommandService
from core.application import HubStatusUsecase, TestUsecase
from common.error import AppException, AuthErrorCode


def get_report_service(request: Request) -> ReportService:
    return request.app.state.report_service


def get_command_service(request: Request) -> CommandService:
    return request.app.state.command_service


def get_hub_status_usecase(request: Request) -> HubStatusUsecase:
    return request.app.state.hub_status_usecase


def get_test_usecase(request: Request) -> TestUsecase:
    return request.app.state.test_usecase


def get_api_key_verifier(request: Request, x_api_key: str = Header(None)):
    api_key = request.app.state.api_key
    if api_key:
        if not x_api_key or not hmac.compare_digest(x_api_key, api_key):
            raise AppException(AuthErrorCode.INVALID_API_KEY)
