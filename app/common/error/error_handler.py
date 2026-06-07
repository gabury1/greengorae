import logging
import traceback
from datetime import datetime
from http import HTTPStatus

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.common.error.app_exception import AppException

logger = logging.getLogger(__name__)


def register_error_handlers(app: FastAPI) -> None:

    @app.exception_handler(AppException)
    async def handle_app_exception(request: Request, exc: AppException) -> JSONResponse:
        logger.error(
            "%s %s → %s", request.method, request.url.path, exc,
            exc_info=True,
        )
        return JSONResponse(
            status_code=exc.error_code.http_status,
            content={
                "status": int(exc.error_code.http_status),
                "error": exc.error_code.http_status.phrase,
                "timestamp": datetime.now().isoformat(),
                "message": exc.error_code.message,
                "path": request.url.path,
            },
        )

    @app.exception_handler(HTTPException)
    async def handle_http_exception(request: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "status": exc.status_code,
                "error": HTTPStatus(exc.status_code).phrase,
                "timestamp": datetime.now().isoformat(),
                "message": exc.detail,
                "path": request.url.path,
            },
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "status": 422,
                "error": HTTPStatus.UNPROCESSABLE_ENTITY.phrase,
                "timestamp": datetime.now().isoformat(),
                "message": str(exc),
                "path": request.url.path,
            },
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "Unhandled exception on %s %s\n%s",
            request.method, request.url.path, traceback.format_exc(),
        )
        return JSONResponse(
            status_code=500,
            content={
                "status": 500,
                "error": HTTPStatus.INTERNAL_SERVER_ERROR.phrase,
                "timestamp": datetime.now().isoformat(),
                "message": "내부 서버 오류가 발생했습니다",
                "path": request.url.path,
            },
        )
