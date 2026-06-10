import logging
import traceback
from datetime import datetime
from http import HTTPStatus

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.common.error.app_exception import AppException

logger = logging.getLogger(__name__)


def _error_body(status: int, code: str, message: str, path: str) -> dict:
    """에러 응답 envelope. code는 FE 분기용 머신리더블 식별자."""
    return {
        "status": status,
        "code": code,
        "error": HTTPStatus(status).phrase,
        "timestamp": datetime.now().isoformat(),
        "message": message,
        "path": path,
    }


def register_error_handlers(app: FastAPI) -> None:

    @app.exception_handler(AppException)
    async def handle_app_exception(request: Request, exc: AppException) -> JSONResponse:
        logger.error(
            "%s %s → %s", request.method, request.url.path, exc,
            exc_info=True,
        )
        return JSONResponse(
            status_code=exc.error_code.http_status,
            content=_error_body(
                status=int(exc.error_code.http_status),
                code=exc.error_code.name,
                message=exc.error_code.message,
                path=request.url.path,
            ),
        )

    @app.exception_handler(HTTPException)
    async def handle_http_exception(request: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_body(
                status=exc.status_code,
                code=HTTPStatus(exc.status_code).name,
                message=exc.detail,
                path=request.url.path,
            ),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=_error_body(
                status=422,
                code="VALIDATION_ERROR",
                message=str(exc),
                path=request.url.path,
            ),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "Unhandled exception on %s %s\n%s",
            request.method, request.url.path, traceback.format_exc(),
        )
        return JSONResponse(
            status_code=500,
            content=_error_body(
                status=500,
                code="INTERNAL_ERROR",
                message="내부 서버 오류가 발생했습니다",
                path=request.url.path,
            ),
        )
