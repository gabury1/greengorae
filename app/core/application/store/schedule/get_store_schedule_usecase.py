"""GetStoreScheduleUsecase — GET /dashboard/stores/{store_id}/schedule.

GET 응답의 special_days는 오늘(KST) 이후만 반환 — 과거 날짜 제거(JSONB 비대화 방지 + 노이즈 제거).
"""

from datetime import datetime, timezone

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models.store.values.schedule import StoreSchedule
from app.core.domain.services.store_schedule_service import strip_past_special_days
from app.core.ports.repositories.store_repository import StoreRepository


class GetStoreScheduleUsecase:
    def __init__(self, store_repository: StoreRepository) -> None:
        self.store_repository = store_repository

    def execute(self, store_id: str) -> StoreSchedule:
        """매장 스케줄을 조회해 과거 special_days를 제거한 뒤 반환한다(없으면 도메인 에러)."""
        schedule = self.store_repository.get_store_schedule(store_id)
        if schedule is None:
            raise AppException(DashboardErrorCode.STORE_NOT_FOUND)
        return strip_past_special_days(schedule, datetime.now(timezone.utc))
