import hmac

from fastapi import Request, Header

from core.domain.services import SensorService
from common.error import AppException, AuthErrorCode


def get_service(request: Request) -> SensorService:
    return request.app.state.service


def get_api_key_verifier(request: Request, x_api_key: str = Header(None)):
    api_key = request.app.state.api_key
    if api_key:
        if not x_api_key or not hmac.compare_digest(x_api_key, api_key):
            raise AppException(AuthErrorCode.INVALID_API_KEY)
