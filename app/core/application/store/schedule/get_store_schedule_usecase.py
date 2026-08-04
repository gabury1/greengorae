"""GetStoreScheduleUsecase — GET /dashboard/stores/{store_id}/schedule.

GET 응답의 special_days는 오늘(KST) 이후만 반환 — 과거 날짜 제거(JSONB 비대화 방지 + 노이즈 제거).

조회 포트(`StoreQueries.get_schedule`)를 쓴다 — 깨진 JSONB 를 빈 값으로 강하하는 관용이
읽기 전용이어야 하기 때문이다(정본 U 의 복원은 엄격하다).
"""

from datetime import datetime
from typing import Callable

from app.common.clock import utc_now
from app.common.error import AppException, StoreErrorCode
from app.core.application.store.schedule.result.store_schedule_result import StoreScheduleResult
from app.core.application.store.schedule.schedule_projection import to_schedule_result
from app.core.domain.services.store_schedule_service import strip_past_special_days
from app.core.ports.queries.store_queries import StoreQueries


class GetStoreScheduleUsecase:
    def __init__(
        self,
        store_queries: StoreQueries,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.store_queries = store_queries
        # clock 규약 §2 — 전에는 `datetime.now(timezone.utc)` 를 직접 읽었다
        # (`test_clock_injection_convention._WALL_CLOCK_READS` 의 동결 인벤토리에
        #  "각 도메인 전환 때 주입으로 올린다"로 적혀 있던 자리).
        self.clock = clock

    def execute(self, store_id: str) -> StoreScheduleResult:
        """매장 스케줄을 조회해 응답 본문 모양으로 만든다.

        1. `StoreQueries.get_schedule` 로 스케줄을 읽는다 — 깨진 JSONB 는 빈 값으로 강하한다
           (관용 파싱은 읽기 전용이다. 정본 U 의 복원은 엄격하다).
        2. 없으면 `STORE_NOT_FOUND` 로 승격한다.
        3. 과거 special_days 제거를 도메인 서비스 `strip_past_special_days` 에 맡긴다.
        4. `to_schedule_result` 로 옮겨 담는다 — 값객체를 그대로 흘리지 않는다.
        """
        schedule = self.store_queries.get_schedule(store_id)
        if schedule is None:
            raise AppException(StoreErrorCode.STORE_NOT_FOUND)
        return to_schedule_result(strip_past_special_days(schedule, self.clock()))
