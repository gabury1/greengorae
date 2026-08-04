"""SaveStoreScheduleUsecase — PUT /dashboard/stores/{store_id}/schedule.

받은 스케줄을 그대로 저장한다. 전에는 과거 `special_days` 를 걷고 저장했는데
(`strip_past_special_days`), 사용자가 명시해 보낸 것을 서버가 조용히 지우는 모양이었다 —
걷은 근거 셋이 실측에서 전부 무너져 2026-08-04 에 함께 지웠다(그 판단의 상세는
`store_schedule_service` 모듈 docstring).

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
from app.core.domain.models.store.values.schedule import StoreSchedule
from app.core.ports.repositories.store_repository import StoreRepository

logger = logging.getLogger(__name__)


class SaveStoreScheduleUsecase:
    def __init__(
        self,
        store_repository: StoreRepository,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.store_repository = store_repository
        self.clock = clock

    def execute(self, store_id: UUID, schedule: StoreSchedule) -> StoreScheduleResult:
        """받은 스케줄을 정리해 저장하고, 저장된 결과를 응답 본문 모양으로 돌려준다.

        1. 정본 U 슬롯(`StoreRepository.update`)으로 저장한다 — 콜백이 `Store.change_schedule`.
           **되돌릴 수 없는 지점이다.** 매장이 없으면 저장소가 `STORE_NOT_FOUND` 를 올린다
           (전에는 이 유즈케이스가 `None` 을 보고 던졌고, 이제 U 슬롯 계약(`-> Store` 고정)이
           진다 — 같은 코드·같은 상태(404)라 wire 계약은 그대로다).
        2. 감사 로그를 남긴다.
        3. `StoreScheduleResult.of` 로 옮겨 담는다 — 값객체를 그대로 흘리지 않는다.

        라우터가 넘기는 StoreScheduleRequest는 도메인 StoreSchedule의 별칭이라 타입이 일치한다.
        """
        now = self.clock()
        saved = self.store_repository.update(
            store_id,
            lambda store: store.change_schedule(schedule, now=now),
        )
        logger.info(
            "매장 스케줄 저장",
            extra={
                "_obs": {
                    "event": "schedule_saved",
                    "log_group": "audit",
                    "payload": {
                        "store_id": str(store_id),
                    },
                }
            },
        )
        return StoreScheduleResult.of(saved.schedule)
