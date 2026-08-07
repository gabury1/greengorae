"""common · Exception — 던져진 실패를 HTTP 응답으로 번역하는 경계.

안쪽이 프레임워크를 모른 채 던진 실패를 여기 한 곳에서만 HTTP 로 바꾼다. 네 종류
(`AppException`·`HTTPException`·`RequestValidationError`·포괄 `Exception`)를 전부 같은
실패 봉투(`status`/`code`/`error`/`timestamp`/`message`/`path`)로 내보내 FE 가 `code` 하나로
기계적 분기를 할 수 있게 하고, 로깅 정책(4xx=warning, 5xx=error+traceback)도 함께 모은다.

- **응답 `code` 는 `AppException` 이 실은 enum 멤버 이름 그대로다.** 어느 카탈로그에서든 멤버
  개명이 곧 API 계약 변경인 이유가 이 줄이다.
- 번역이 한 곳이어야 같은 실패가 늘 같은 응답으로 나간다. 라우터가 따로 번역하기 시작하면
  그 보장이 깨진다.
- 요청 원문을 로그로 내보내지 않는다 — 검증 실패는 필드별 요약만 남기고(원문에 provider
  크리덴셜이 섞인다), 예상 밖 예외는 클라이언트에 고정 메시지만 돌려준다.
"""

import logging
import traceback
from datetime import datetime, timezone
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
        "timestamp": datetime.now(timezone.utc).isoformat(),  # tz-aware — 컨테이너 TZ 무관
        "message": message,
        "path": path,
    }


def _validation_summary(exc: RequestValidationError) -> str:
    """RequestValidationError를 'body.field: 사유' 형태의 필드별 요약으로 변환.

    str(exc)는 pydantic raw 덤프(input=..., url=...)를 포함해 내부 구현이 새므로
    loc 경로 + msg만 추려서 노출한다.
    """
    parts = []
    for error in exc.errors():
        loc = ".".join(str(piece) for piece in error.get("loc", ()))
        msg = error.get("msg", "Invalid input")
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(parts) or "요청이 유효하지 않습니다"


def register_error_handlers(app: FastAPI) -> None:
    """예외 핸들러 네 종을 앱에 등록한다.

    Args:
        app: 핸들러를 붙일 FastAPI 인스턴스. 기동 시 한 번만 부른다.
    Returns:
        없음. 앱의 핸들러 표를 바꾸는 것이 이 함수의 전부다.
    """

    @app.exception_handler(AppException)
    async def handle_app_exception(request: Request, exc: AppException) -> JSONResponse:
        # B-d: 4xx는 기대된 거부(검증/권한/중복 등) — traceback 없이 코드·메시지만.
        # 500+만 운영 이슈로 보고 ERROR + traceback을 남긴다.
        if int(exc.error_code.http_status) >= 500:
            logger.error(
                "%s %s → %s",
                request.method,
                request.url.path,
                exc,
                exc_info=True,
                extra={
                    "_obs": {
                        "event": "request_error",
                        "log_group": "system",
                        "payload": {
                            "method": request.method,
                            "path": request.url.path,
                            "error_code": exc.error_code.name,
                            "status": int(exc.error_code.http_status),
                        },
                    }
                },
            )
        else:
            logger.warning(
                "%s %s → %s %s: %s",
                request.method,
                request.url.path,
                int(exc.error_code.http_status),
                exc.error_code.name,
                exc.message,
            )
        return JSONResponse(
            status_code=exc.error_code.http_status,
            content=_error_body(
                status=int(exc.error_code.http_status),
                code=exc.error_code.name,
                message=exc.message,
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
        # Provider credential 같은 request 원문이 로그에 남지 않도록 필드별 요약만 기록한다.
        logger.warning(
            "validation error on %s %s: %s",
            request.method,
            request.url.path,
            _validation_summary(exc),
        )
        return JSONResponse(
            status_code=422,
            content=_error_body(
                status=422,
                code="VALIDATION_ERROR",
                message=_validation_summary(exc),
                path=request.url.path,
            ),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        # 위 핸들러에 안 걸린 진짜 예상 밖 예외 — 항상 500 + traceback으로 남기고,
        # 내부 구현이 새지 않도록 클라이언트엔 고정 메시지만 반환한다.
        logger.error(
            "Unhandled exception on %s %s\n%s",
            request.method,
            request.url.path,
            traceback.format_exc(),
            extra={
                "_obs": {
                    "event": "request_error",
                    "log_group": "system",
                    "payload": {
                        "method": request.method,
                        "path": request.url.path,
                        "error_code": "INTERNAL_ERROR",
                        "status": 500,
                    },
                }
            },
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
