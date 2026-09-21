"""관측(observability) 로깅 프로바이더."""

import logging

from app.common.logging.context import (
    RequestIdMiddleware,
    get_request_id,
    request_id_var,
)
from app.common.logging.formatter import JsonFormatter
from app.common.logging.setup import LoggingHandle, setup_logging


def get_logger(name: str) -> logging.Logger:
    """logging.getLogger(name) 얇은 래퍼 — import 일관성용."""
    # WHY: getLogger를 직접 부르는 대신 이 파사드를 거치게 해 호출부가 stdlib 대신
    #      app.common.logging 하나만 바라보게 한다(향후 로거 구현 교체 시 여기만 손봄).
    return logging.getLogger(name)


__all__ = [
    "setup_logging",
    "get_logger",
    "LoggingHandle",
    "JsonFormatter",
    "RequestIdMiddleware",
    "get_request_id",
    "request_id_var",
]
