"""application · Usecase — 사장님 설정 화면(온도범위·영업시간)을 한 번에 답한다.

조회 투영을 `MobileSettingsResult` 로 옮겨 담는다.

- 밟는 순서: `StoreQueries.get_settings` 조회 → 부재 승격 → Result 조립
- 규칙을 맡기는 도메인 서비스: 없다(판정이 부재 승격 하나뿐이다)
- 트랜잭션 경계: 열지 않는다(읽기 한 번)
- NOTE 요일 일곱을 채우는 정규화가 `BusinessHoursResult.of` 에서 일어난다. 저장값에
  요일이 하나만 있어도 응답은 일곱이다 — 그 보장이 없으면 화면이 요일을 잃는다.
"""

from typing import Optional

from pydantic import BaseModel

from app.common.error import AppException, MobileErrorCode
from app.core.application.store.settings.result.business_hours_result import BusinessHoursResult
from app.core.application.store.settings.result.temperature_range_result import (
    TemperatureRangeResult,
)
from app.core.domain.models.auth.values.session import MobileSession
from app.core.ports.queries.store_queries import StoreQueries


class MobileSettingsResult(BaseModel):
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
    def __init__(self, store_queries: StoreQueries):
        # 구체 저장소가 아닌 포트 타입으로 주입받아 인프라 교체에 열려 있음.
        self.store_queries = store_queries

    def execute(self, *, session: MobileSession) -> MobileSettingsResult:
        """세션이 가리키는 매장의 설정을 응답 본문 모양으로 만든다.

        1. `StoreQueries.get_settings` 로 설정 투영을 읽는다 — 깨진 `business_hours` JSONB 는
           어댑터가 빈 값으로 강하한다.
        2. 없으면 도메인 에러로 승격한다.
        3. `MobileSettingsResult` 로 옮겨 담는다 — 요일 일곱을 채우는 정규화가 이때 일어난다.

        Args:
            session: 어느 매장 설정인지를 정한다. `store_id` 만 쓴다.
        Returns:
            온도범위와 영업시간. 둘은 각각 따로 빌 수 있다(미설정).
        Raises:
            AppException: 설정이 없으면 `MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND`.
        """
        settings = self.store_queries.get_settings(session.store_id)
        if settings is None:
            raise AppException(MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND)
        return MobileSettingsResult(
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
