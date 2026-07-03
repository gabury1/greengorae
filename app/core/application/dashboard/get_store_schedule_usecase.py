"""GetStoreScheduleUsecase — GET /dashboard/stores/{store_id}/schedule.

GET 응답의 special_days는 오늘(KST) 이후만 반환 — 과거 날짜 제거(JSONB 비대화 방지 + 노이즈 제거).
"""
from datetime import datetime
from zoneinfo import ZoneInfo

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models.schedule import OperatingSchedule, StoreSchedule
from app.core.ports.repository import SensorRepository

_KST = ZoneInfo("Asia/Seoul")


def _filter_past_special_days(schedule: StoreSchedule) -> StoreSchedule:
    """오늘(KST) 이전 날짜의 special_days를 제거한 새 StoreSchedule 반환."""
    today_str = datetime.now(_KST).date().isoformat()
    filtered = [
        sd for sd in schedule.operating.special_days
        if sd.date >= today_str
    ]
    if len(filtered) == len(schedule.operating.special_days):
        return schedule

    new_operating = OperatingSchedule(
        hours=schedule.operating.hours,
        special_days=filtered,
        closed_on_holidays=schedule.operating.closed_on_holidays,
    )
    return StoreSchedule(operating=new_operating, temperature=schedule.temperature)


class GetStoreScheduleUsecase:
    def __init__(self, repo: SensorRepository) -> None:
        self.repo = repo

    def execute(self, store_id: str) -> StoreSchedule:
        schedule = self.repo.get_store_schedule(store_id)
        if schedule is None:
            raise AppException(DashboardErrorCode.STORE_NOT_FOUND)
        return _filter_past_special_days(schedule)
