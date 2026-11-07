"""application · Usecase — 앱이 지금 DB 에 닿는지 확인한다(로드 밸런서 헬스 체크)."""

import logging

from app.common.error import AppException, InfraErrorCode
from app.core.application.ops.result.database_readiness_result import DatabaseReadinessResult
from app.core.ports.external.database_readiness import DatabaseReadiness

logger = logging.getLogger(__name__)


class CheckDatabaseReadinessUsecase:
    def __init__(self, database_readiness: DatabaseReadiness):
        self.database_readiness = database_readiness

    def execute(self) -> DatabaseReadinessResult:
        """DB 에 한 번 닿아 보고, 닿으면 `ok` 를 낸다.

        1. `DatabaseReadiness.ping` 으로 DB 에 닿아 본다(시간 제한은 어댑터가 진다)
        2. 어떤 이유로든 실패하면 DB_NOT_READY(503) 로 승격한다

        Raises:
            AppException(InfraErrorCode.DB_NOT_READY): DB 에 닿지 못했거나 시간 제한을 넘겼다.
        """
        # 1 닿아 본다.
        try:
            self.database_readiness.ping()
        except Exception as exc:
            # 2 실패 종류를 가르지 않는다 — 로드 밸런서에게는 「지금 이 대로 보내지 마라」 하나다.
            logger.warning(
                "database readiness check failed: %s",
                exc,
                extra={
                    "_obs": {
                        "event": "database_readiness_failed",
                        "log_group": "system",
                        "payload": {"error_type": type(exc).__name__},
                    }
                },
            )
            raise AppException(InfraErrorCode.DB_NOT_READY) from exc
        return DatabaseReadinessResult()
