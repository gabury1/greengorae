"""GetStoreScheduleUsecase — GET /dashboard/stores/{store_id}/schedule.

조회 포트(`StoreQueries.get_schedule`)를 쓴다 — 깨진 JSONB 를 빈 값으로 강하하는 관용이
읽기 전용이어야 하기 때문이다(정본 U 의 복원은 엄격하다).

저장된 것을 그대로 보여준다. 전에는 과거 `special_days` 를 걷어서 냈는데
(`strip_past_special_days`), 그러면 조회가 저장값과 다른 것을 답하게 된다 — 걷은 근거
셋이 실측에서 전부 무너져 2026-08-04 에 함께 지웠다(그 판단의 상세는
`store_schedule_service` 모듈 docstring).
"""

from app.common.error import AppException, StoreErrorCode
from app.core.application.store.schedule.result.store_schedule_result import StoreScheduleResult
from app.core.ports.queries.store_queries import StoreQueries


class GetStoreScheduleUsecase:
    def __init__(self, store_queries: StoreQueries) -> None:
        self.store_queries = store_queries

    def execute(self, store_id: str) -> StoreScheduleResult:
        """매장 스케줄을 조회해 응답 본문 모양으로 만든다.

        1. `StoreQueries.get_schedule` 로 스케줄을 읽는다 — 깨진 JSONB 는 빈 값으로 강하한다
           (관용 파싱은 읽기 전용이다. 정본 U 의 복원은 엄격하다).
        2. 없으면 `STORE_NOT_FOUND` 로 승격한다.
        3. `StoreScheduleResult.of` 로 옮겨 담는다 — 값객체를 그대로 흘리지 않는다.

        시계를 안 읽는다 — 날짜로 거르는 일이 없어졌다.
        """
        schedule = self.store_queries.get_schedule(store_id)
        if schedule is None:
            raise AppException(StoreErrorCode.STORE_NOT_FOUND)
        return StoreScheduleResult.of(schedule)
