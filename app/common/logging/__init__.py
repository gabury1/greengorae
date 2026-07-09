"""관측(observability) 로깅 프로바이더.

앱→Loki 직접 push 파이프라인의 인프라 토대. 로그 1줄 = envelope+payload JSON.

사용:
    from app.common.config import Settings
    from app.common.logging import setup_logging, RequestIdMiddleware
    settings = Settings()
    handle = setup_logging(settings)  # 루트 로거에 핸들러 부착
    handle.start()                    # (lifespan) Loki listener 기동
    ...
    handle.stop()                     # (lifespan 종료) 큐 flush 후 정지

로그 남기기(다음 단계에서 각 지점에 심음) — 관측 필드는 예약어 충돌 방지를 위해
`_obs` 네임스페이스 dict 하나에 격리해 넘긴다:
    import logging
    logger = logging.getLogger(__name__)
    logger.info("로그인 성공", extra={"_obs": {
        "event": "auth_login_success",
        "log_group": "audit",
        "payload": {"member_id": "u-3", "store_id": 5},
    }})
"""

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
