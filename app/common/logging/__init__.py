# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Common · 크로스커팅   [폴더: logging]
# 왜 이 레이어인가: 로깅 서브시스템의 공개 파사드(패키지 __init__)다. setup_logging·
#   LoggingHandle·JsonFormatter·RequestIdMiddleware 등 하위 모듈 심볼을 한 곳으로 재수출하고
#   get_logger 얇은 래퍼만 정의한다. 로깅은 어느 레이어(도메인·유스케이스·어댑터)에서든
#   호출되는 횡단 관심사라 특정 레이어(ports/domain/application/adapters) 어디에도 속하지 않는다.
# 의존 규칙: 크로스커팅은 어느 레이어에서도 import될 수 있지만, 그 자신은 비즈니스 레이어
#   (domain·application·adapters)를 역으로 import하면 안 된다(순환·오염 방지). stdlib·공통설정만 허용.
# 경계 점검: ✅ import 대상은 stdlib logging과 같은 패키지 하위 모듈(app.common.logging.*)뿐 —
#   domain/application/adapters를 끌어오지 않아 횡단 유틸의 단방향 의존을 지킨다.
# ═══════════════════════════════════════════════════════

"""관측(observability) 로깅 프로바이더.

앱→Loki 직접 push 파이프라인의 인프라 토대. 로그 1줄 = envelope+payload JSON.

이 파일(패키지 파사드)의 책임: 로깅 하위 모듈(context·formatter·setup)의 핵심 심볼을
단일 진입점으로 모아 재수출해 호출부의 import 경로를 안정화한다. 실제 구현은 하위 모듈에 있고
여기서는 조립·노출만 한다. 주요 협력자는 setup(핸들러 부착·Loki listener), context(요청 ID 전파
미들웨어), formatter(JSON 직렬화)이며 표준 logging 모듈 위에 얇게 얹혀 있다.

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
