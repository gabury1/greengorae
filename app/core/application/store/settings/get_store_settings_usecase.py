"""application · Usecase — 사장님 설정 화면(온도범위·영업시간)을 한 번에 답한다."""

from typing import Optional

from pydantic import BaseModel

from app.common.error import AppException, MobileErrorCode
from app.core.application.store.settings.result.business_hours_result import BusinessHoursResult
from app.core.application.store.settings.result.temperature_range_result import (
    TemperatureRangeResult,
)
from app.core.domain.models.auth.values.session import MobileSession
from app.core.ports.queries.store_queries import StoreQueries


class StoreSettingsResult(BaseModel):
    """application · Result — 사장님 설정 화면의 응답 본문.

    `GetStoreSettingsUsecase` 의 반환이며 그대로 응답 본문이 된다. 두 조각을 품는데 각각
    따로 비므로, 소비자는 둘을 독립으로 그려야 한다.
    """

    temperature_range: Optional[TemperatureRangeResult] = None
    # 활성 대표 정책이 없거나 저장값이 비유한(NaN/inf)이면 없다 — 어댑터가 그때 None 을 준다.
    business_hours: Optional[BusinessHoursResult] = None
    # 영업시간을 한 번도 저장하지 않은 매장(레거시·신규)이면 없다. 빈 weekly 로 위장하지 않는다.


# TODO : 현재는 매장 하나를 가정하고 짜여진 코드
class GetStoreSettingsUsecase:
    """세션이 가리키는 매장의 설정을 응답 본문 모양으로 만든다."""

    def __init__(self, store_queries: StoreQueries):
        self.store_queries = store_queries

    def execute(self, *, session: MobileSession) -> StoreSettingsResult:
        """세션이 가리키는 매장의 설정을 응답 본문 모양으로 만든다.

        1. `StoreQueries.get_settings` 로 설정 투영을 읽는다 — 깨진 `business_hours` JSONB 는
           어댑터가 `StoreErrorCode.STORE_SCHEDULE_CORRUPTED` 로 막는다.
        2. 없으면 도메인 에러로 승격한다.
        3. `StoreSettingsResult` 로 옮겨 담는다 — 도메인 값객체를 응답에 그대로 흘리지 않는다.

        Args:
            session: 어느 매장 설정인지를 정한다. `store_id` 만 쓴다.
        Returns:
            온도범위와 영업시간. 둘은 각각 따로 빌 수 있다(미설정).
        Raises:
            AppException: 설정이 없으면 `MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND`.
                저장된 영업시간이 깨졌으면 `StoreErrorCode.STORE_SCHEDULE_CORRUPTED`(어댑터가 올린다).
        """
        settings = self.store_queries.get_settings(session.store_id)
        if settings is None:
            raise AppException(MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND)
        return StoreSettingsResult(
            temperature_range=(
                TemperatureRangeResult.of(settings.temperature_range)
                if settings.temperature_range is not None
                else None
            ),
            business_hours=(
                BusinessHoursResult.of(settings.business_hours)
                if settings.business_hours is not None
                else None
            ),
        )
