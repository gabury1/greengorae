"""매장(store) 유스케이스 공개 API 모음."""

from app.core.application.store.schedule import (
    GetStoreScheduleUsecase,
    SaveStoreScheduleUsecase,
)
from app.core.application.store.settings import (
    GetStoreSettingsUsecase,
    UpdateStoreBusinessHoursUsecase,
    UpdateStoreTemperatureRangeUsecase,
)
from app.core.application.store.store import (
    CreateStoreUsecase,
    GetStoreDetailUsecase,
    GetMobileHomeUsecase,
    ListStoresUsecase,
)

# __all__: 배럴의 공개 계약 — 여기 나열된 이름만 이 패키지의 안정 API로 보장한다.
__all__ = [
    "CreateStoreUsecase",
    "GetMobileHomeUsecase",
    "GetStoreSettingsUsecase",
    "GetStoreDetailUsecase",
    "GetStoreScheduleUsecase",
    "ListStoresUsecase",
    "SaveStoreScheduleUsecase",
    "UpdateStoreBusinessHoursUsecase",
    "UpdateStoreTemperatureRangeUsecase",
]
