"""매장(store) 유스케이스 공개 API 모음.

application/store 하위의 관심사별 서브패키지(store·settings·schedule)를 한 네임스페이스로
재노출하는 배럴(barrel) 모듈. 목적: 인바운드 어댑터(HTTP 라우터 등)와 DI 배선이 개별 파일
경로를 알 필요 없이 `from app.core.application.store import ...` 한 줄로 유스케이스를 주입받게 한다.

핵심 책임: 재export만 담당 — 매장 자체(store: 생성·상세·목록·상태 스냅샷)·설정(settings:
설정·영업시간·온도범위)·스케줄(schedule) 유스케이스를 묶는다. 여기서 직접 포트/도메인을
다루지는 않는다.
"""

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
    GetStoreStatusSnapshotUsecase,
    ListStoresUsecase,
)

# __all__: 배럴의 공개 계약 — 여기 나열된 이름만 이 패키지의 안정 API로 보장한다.
__all__ = [
    "CreateStoreUsecase",
    "GetStoreStatusSnapshotUsecase",
    "GetStoreSettingsUsecase",
    "GetStoreDetailUsecase",
    "GetStoreScheduleUsecase",
    "ListStoresUsecase",
    "SaveStoreScheduleUsecase",
    "UpdateStoreBusinessHoursUsecase",
    "UpdateStoreTemperatureRangeUsecase",
]
