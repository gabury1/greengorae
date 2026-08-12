"""application · Usecase — 대시보드 매장 스케줄을 저장된 대로 보여준다.

걸러내거나 덧붙이지 않는다 — 조회가 저장값과 다른 것을 답하면 화면에서 "왜 안 보이지"가
생긴다.

- 밟는 순서: `StoreQueries.get_schedule` 조회 → 부재 승격 → Result 조립
- 규칙을 맡기는 도메인 서비스: 없다(판정이 부재 승격 하나뿐이다)
- 트랜잭션 경계: 열지 않는다(읽기 한 번)
- NOTE 정본이 아니라 조회 포트를 쓴다. 깨진 JSONB 를 빈 값으로 강하하는 관용이 읽기
  전용이어야 하기 때문이다 — 정본 U 의 복원은 엄격하다(04 §I).
"""

from app.common.error import AppException, StoreErrorCode
from app.core.application.store.schedule.result.store_schedule_result import StoreScheduleResult
from app.core.ports.queries.store_queries import StoreQueries


class GetStoreScheduleUsecase:
    def __init__(self, store_queries: StoreQueries) -> None:
        self.store_queries = store_queries

    def execute(self, *, store_id: str) -> StoreScheduleResult:
        """매장 스케줄을 저장된 대로 응답 본문 모양으로 만든다.

        1. `StoreQueries.get_schedule` 로 스케줄을 읽는다 — 깨진 JSONB 는 어댑터가 빈 값으로
           강하한다(관용 파싱은 읽기 전용이다).
        2. 없으면 도메인 에러로 승격한다.
        3. `StoreScheduleResult.of` 로 옮겨 담는다 — 값객체를 그대로 흘리지 않는다.

        Args:
            store_id: 조회할 매장. 라우터가 `UUID` 로 걸러 `str` 로 접어 넘긴다.
        Returns:
            저장된 스케줄. 지난 `special_days` 도 걸러내지 않고 그대로 싣는다.
        Raises:
            AppException: 매장이 없으면 `StoreErrorCode.STORE_NOT_FOUND`.
        """
        schedule = self.store_queries.get_schedule(store_id)
        if schedule is None:
            raise AppException(StoreErrorCode.STORE_NOT_FOUND)
        return StoreScheduleResult.of(schedule)
