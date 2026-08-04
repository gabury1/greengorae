"""SaveStoreScheduleUsecase — PUT /dashboard/stores/{store_id}/schedule.

저장 시 과거 special_days를 자동 제거(오늘 이전 날짜 정리 — JSONB 비대화 방지).

정본 U 슬롯(`StoreRepository.update`)을 쓴다. 콜백은 `Store.change_schedule` 이다.
⚠️ **복원이 엄격해졌다** — 저장된 `schedule` JSONB 가 깨져 있으면 저장소가 예외를 올린다
(구 `save_store_schedule` 은 쓰기 전에 읽지 않았으므로 이 경로 자체가 없었다). 관용
강하는 조회(`GET /schedule`)에만 남는다. 근거: 04 §I — U 는 통짜 UPDATE 라 읽기 전용
관용이 그대로 쓰기 파괴가 된다.
"""

import logging
from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.core.application.store.schedule.result.store_schedule_result import StoreScheduleResult
from app.core.application.store.schedule.schedule_projection import to_schedule_result
from app.core.domain.models.store.values.schedule import StoreSchedule
from app.core.domain.services.store_schedule_service import strip_past_special_days
from app.core.ports.repositories.store_repository import StoreRepository

logger = logging.getLogger(__name__)


class SaveStoreScheduleUsecase:
    def __init__(
        self,
        store_repository: StoreRepository,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.store_repository = store_repository
        # clock 규약 §2 — 전에는 `datetime.now(timezone.utc)` 를 직접 읽었다.
        self.clock = clock

    def execute(self, store_id: UUID, schedule: StoreSchedule) -> StoreScheduleResult:
        """받은 스케줄을 정리해 저장하고, 저장된 결과를 응답 본문 모양으로 돌려준다.

        1. 과거 special_days 제거를 도메인 서비스 `strip_past_special_days` 에 맡긴다.
        2. 정본 U 슬롯(`StoreRepository.update`)으로 저장한다 — 콜백이 `Store.change_schedule`.
           **되돌릴 수 없는 지점이다.** 매장이 없으면 저장소가 `STORE_NOT_FOUND` 를 올린다
           (전에는 이 유즈케이스가 `None` 을 보고 던졌고, 이제 U 슬롯 계약(`-> Store` 고정)이
           진다 — 같은 코드·같은 상태(404)라 wire 계약은 그대로다).
        3. 감사 로그를 남긴다 — 걷어낸 과거 날짜 수를 함께 싣는다.
        4. `to_schedule_result` 로 옮겨 담는다 — 값객체를 그대로 흘리지 않는다.

        라우터가 넘기는 StoreScheduleRequest는 도메인 StoreSchedule의 별칭이라 타입이 일치한다.
        """
        now = self.clock()
        cleaned = strip_past_special_days(schedule, now)
        removed_past_special_days = len(schedule.operating.special_days) - len(cleaned.operating.special_days)
        saved = self.store_repository.update(
            store_id,
            lambda store: store.change_schedule(cleaned, now=now),
        )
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
        return to_schedule_result(saved.schedule)
