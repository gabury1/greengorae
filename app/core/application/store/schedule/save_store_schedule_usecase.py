"""application · Usecase — 대시보드가 보낸 매장 스케줄을 그대로 저장한다.

받은 것을 걸러내지 않는다 — 사용자가 명시해 보낸 것을 서버가 조용히 지우면 안 된다.

- 밟는 순서: 정본 U 슬롯으로 저장(콜백 `Store.change_schedule`) → 감사 로그 → Result 조립
- 규칙을 맡기는 도메인 서비스: 없다(값 규칙은 `StoreSchedule` 값객체가 진다)
- 트랜잭션 경계: U 슬롯 안이다 — 이 유즈케이스가 따로 열지 않는다
- 부작용: `stores.schedule` 을 쓴다. 되돌릴 수 없다
- NOTE U 슬롯의 복원은 엄격하다. 저장된 `schedule` JSONB 가 깨져 있으면 저장소가 예외를
  올려 이 경로가 막힌다 — 그 매장을 빠져나오게 할지는 08 문서 D2.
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

    def execute(self, *, store_id: UUID, schedule: StoreSchedule) -> StoreScheduleResult:
        """받은 스케줄을 저장하고, 저장된 결과를 응답 본문 모양으로 돌려준다.

        1. 정본 U 슬롯(`StoreRepository.update`)으로 저장한다 — 콜백이 `Store.change_schedule`.
           **되돌릴 수 없는 지점이다.**
        2. 감사 로그를 남긴다.
        3. `StoreScheduleResult.of` 로 옮겨 담는다.

        Args:
            store_id: 저장할 매장.
            schedule: 저장할 스케줄. 라우터가 넘기는 요청 타입이 이 값객체의 별칭이다.
        Returns:
            저장된 스케줄. 조회와 같은 본문 모양이다.
        Raises:
            AppException: 매장이 없으면 저장소가 `StoreErrorCode.STORE_NOT_FOUND` 를 올린다.
                저장된 `schedule` JSONB 가 깨져 있으면 복원 실패가 그대로 올라온다(08 D2).
        """
        now = self.clock()

        # 1 정본 U 슬롯으로 저장한다. **되돌릴 수 없는 지점이다.** 복원이 엄격해서
        #   저장된 JSONB 가 깨져 있으면 여기서 막힌다(08 D2).
        saved = self.store_repository.update(
            store_id,
            lambda store: store.change_schedule(schedule, now=now),
        )

        # 2 되돌릴 수 없는 관리 이벤트라 audit 그룹에 남긴다.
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

        # 3 저장된 것을 조회와 같은 본문으로 되비춘다.
        return StoreScheduleResult.of(saved.schedule)
