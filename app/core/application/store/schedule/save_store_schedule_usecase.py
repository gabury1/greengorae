"""SaveStoreScheduleUsecase — PUT /dashboard/stores/{store_id}/schedule.

저장 시 과거 special_days를 자동 제거(오늘 이전 날짜 정리 — JSONB 비대화 방지).
"""

import logging
from datetime import datetime, timezone

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models.store.values.schedule import StoreSchedule
from app.core.domain.services.store_schedule_service import strip_past_special_days
from app.core.ports.repositories.store_repository import StoreRepository

logger = logging.getLogger(__name__)


class SaveStoreScheduleUsecase:
    def __init__(self, store_repository: StoreRepository) -> None:
        self.store_repository = store_repository

    def execute(self, store_id: str, schedule: StoreSchedule) -> StoreSchedule:
        """과거 special_days를 정리한 스케줄을 저장하고, 매장 없으면 도메인 에러로 승격한다.

        라우터가 넘기는 StoreScheduleRequest는 도메인 StoreSchedule의 별칭이므로 타입이 일치한다.
        """
        cleaned = strip_past_special_days(schedule, datetime.now(timezone.utc))
        removed_past_special_days = len(schedule.operating.special_days) - len(cleaned.operating.special_days)
        saved = self.store_repository.save_store_schedule(store_id, cleaned)
        if saved is None:
            raise AppException(DashboardErrorCode.STORE_NOT_FOUND)
        logger.info(
            "매장 스케줄 저장",
            extra={
                "_obs": {
                    "event": "schedule_saved",
                    "log_group": "audit",
                    "payload": {
                        "store_id": str(store_id),
                        "removed_past_special_days": removed_past_special_days,
                    },
                }
            },
        )
        return saved
