"""SaveStoreScheduleUsecase — PUT /dashboard/stores/{store_id}/schedule.

저장 시 과거 special_days를 자동 제거(오늘 이전 날짜 정리 — JSONB 비대화 방지).
트랜잭션 commit은 repo 메서드 내부에서 처리(engine.begin()).
"""
import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models.schedule import OperatingSchedule, StoreSchedule
from app.core.ports.repository import SensorRepository

logger = logging.getLogger(__name__)

_KST = ZoneInfo("Asia/Seoul")


def _strip_past_special_days(schedule: StoreSchedule) -> StoreSchedule:
    """오늘(KST) 이전 날짜의 special_days를 제거한 새 StoreSchedule을 반환."""
    # date.today()는 컨테이너 TZ(UTC)를 따라 KST 자정~09:00에 어제 날짜가 됨 — KST 명시 변환.
    today_str = datetime.now(timezone.utc).astimezone(_KST).date().isoformat()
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
        removed_past_special_days = (
            len(schedule.operating.special_days) - len(cleaned.operating.special_days)
        )
        saved = self.repo.save_store_schedule(store_id, cleaned)
        if saved is None:
            raise AppException(DashboardErrorCode.STORE_NOT_FOUND)
        logger.info(
            "매장 스케줄 저장",
            extra={"_obs": {
                "event": "schedule_saved",
                "log_group": "audit",
                "payload": {
                    "store_id": str(store_id),
                    "removed_past_special_days": removed_past_special_days,
                },
            }},
        )
        return saved
