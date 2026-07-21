"""매장(store) 유스케이스 공개 API 모음.

application/store 하위의 개별 유스케이스 클래스를 한 네임스페이스로 재노출하는 배럴(barrel) 모듈.
목적: 인바운드 어댑터(HTTP 라우터 등)와 DI 배선이 개별 파일 경로를 알 필요 없이
`from app.core.application.store import ...` 한 줄로 유스케이스를 주입받게 한다.

핵심 책임: 재export만 담당 — 생성/조회/스케줄/모바일(홈·설정·영업시간·온도범위) 유스케이스를 묶는다.
주요 협력자: 노출하는 각 *Usecase 클래스(도메인·포트를 조율). 여기서 직접 포트/도메인을 다루지는 않는다.
"""

from app.core.application.store.create_store_usecase import CreateStoreUsecase
from app.core.application.store.get_store_status_snapshot_usecase import GetStoreStatusSnapshotUsecase
from app.core.application.store.get_store_settings_usecase import GetStoreSettingsUsecase
from app.core.application.store.get_store_detail_usecase import GetStoreDetailUsecase
from app.core.application.store.get_store_schedule_usecase import GetStoreScheduleUsecase
from app.core.application.store.list_stores_usecase import ListStoresUsecase
from app.core.application.store.save_store_schedule_usecase import SaveStoreScheduleUsecase
from app.core.application.store.update_store_business_hours_usecase import UpdateStoreBusinessHoursUsecase
from app.core.application.store.update_store_temperature_range_usecase import (
    UpdateStoreTemperatureRangeUsecase,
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
