"""SaveStoreScheduleUsecase — PUT /dashboard/stores/{store_id}/schedule.

저장 시 과거 special_days를 자동 제거(오늘 이전 날짜 정리 — JSONB 비대화 방지).
트랜잭션 commit은 repo 메서드 내부에서 처리(engine.begin()).
"""
from datetime import date

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models.schedule import OperatingSchedule, StoreSchedule
from app.core.ports.repository import SensorRepository


def _strip_past_special_days(schedule: StoreSchedule) -> StoreSchedule:
    """오늘(KST) 이전 날짜의 special_days를 제거한 새 StoreSchedule을 반환."""
    today_str = date.today().isoformat()  # YYYY-MM-DD (KST 기준)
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


class SaveStoreScheduleUsecase:
    def __init__(self, repo: SensorRepository) -> None:
        self.repo = repo

    def execute(self, store_id: str, schedule: StoreSchedule) -> StoreSchedule:
        cleaned = _strip_past_special_days(schedule)
        saved = self.repo.save_store_schedule(store_id, cleaned)
        if saved is None:
            raise AppException(DashboardErrorCode.STORE_NOT_FOUND)
        return saved
