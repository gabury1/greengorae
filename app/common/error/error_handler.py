# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Common · 크로스커팅   [폴더: error]
# 왜 이 레이어인가: FastAPI 앱에 예외 핸들러를 배선(register)해, 어느 레이어에서
#   던져진 예외든 일관된 JSON envelope(status/code/error/timestamp/message/path)로
#   번역하고 로깅 정책(4xx=warning, 5xx=error+traceback)을 한 곳에 모은다.
#   특정 유스케이스에 속하지 않고 모든 요청 경로를 횡단하는 관심사 → 크로스커팅.
# 의존 규칙: Common은 레이어를 횡단하므로 프레임워크(fastapi)·표준lib 의존 허용.
#   단, 도메인/애플리케이션의 구체 로직을 끌어와선 안 되고 계약(예외 타입)만 참조.
# 경계 점검: ✅ import는 fastapi(프레임워크)·표준lib·app.common.error.app_exception(같은
#   common 레이어의 예외 계약)뿐. domain/application/adapters 어느 안쪽 레이어도
#   직접 참조하지 않아 크로스커팅 배선의 경계를 지킴.
# ═══════════════════════════════════════════════════════
"""FastAPI 전역 예외 핸들러 배선 모듈.

목적: 애플리케이션 전역에서 발생하는 예외를 단일 JSON 응답 규격으로 통일해
FE가 code 필드로 기계적 분기를 할 수 있게 하고, 심각도별 로깅 정책을 일원화한다.

핵심 책임:
- `_error_body`: 모든 에러 응답의 envelope 생성기(단일 포맷 소스).
- `register_error_handlers`: AppException / HTTPException / RequestValidationError /
  포괄 Exception 4종 핸들러를 앱에 등록.

주요 협력자: FastAPI(app 인스턴스), 도메인/유스케이스가 던지는 `AppException`
(error_code로 http_status·머신리더블 name 보유), pydantic의 RequestValidationError.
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
