#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case (패키지 애그리게이터)   [폴더: application/store]
# 왜 이 레이어인가: 매장(store) 유스케이스 클래스들을 한 지점에서 모아 재노출하는 패키지 __init__.
#   자체 로직·조율은 없지만, 노출 대상이 전부 "도메인+포트를 조율하는 유스케이스"이므로
#   이 진입점의 소속도 Application 계층이다. 바깥(어댑터)이 개별 모듈 경로 대신 이 패키지로 유스케이스를 집어간다.
# 의존 규칙: application은 ports·domain만 참조. adapters·fastapi·sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import 대상이 모두 app.core.application.store.* (동일 계층 내부 유스케이스)뿐 —
#   인프라/어댑터/프레임워크를 끌어오지 않아 안→바깥 역참조 없음.
#═══════════════════════════════════════════════════════
"""매장(store) 유스케이스 공개 API 모음.

application/store 하위의 개별 유스케이스 클래스를 한 네임스페이스로 재노출하는 배럴(barrel) 모듈.
목적: 인바운드 어댑터(HTTP 라우터 등)와 DI 배선이 개별 파일 경로를 알 필요 없이
`from app.core.application.store import ...` 한 줄로 유스케이스를 주입받게 한다.

핵심 책임: 재export만 담당 — 생성/조회/스케줄/모바일(홈·설정·영업시간·온도범위) 유스케이스를 묶는다.
주요 협력자: 노출하는 각 *Usecase 클래스(도메인·포트를 조율). 여기서 직접 포트/도메인을 다루지는 않는다.
"""

from app.core.application.store.create_store_usecase import CreateStoreUsecase
from app.core.application.store.get_mobile_home_usecase import GetMobileHomeUsecase
from app.core.application.store.get_mobile_settings_usecase import GetMobileSettingsUsecase
from app.core.application.store.get_store_detail_usecase import GetStoreDetailUsecase
from app.core.application.store.get_store_schedule_usecase import GetStoreScheduleUsecase
from app.core.application.store.list_stores_usecase import ListStoresUsecase
from app.core.application.store.save_store_schedule_usecase import SaveStoreScheduleUsecase
from app.core.application.store.update_mobile_business_hours_usecase import UpdateMobileBusinessHoursUsecase
from app.core.application.store.update_mobile_temperature_range_usecase import UpdateMobileTemperatureRangeUsecase

# __all__: 배럴의 공개 계약 — 여기 나열된 이름만 이 패키지의 안정 API로 보장한다.
__all__ = [
    "CreateStoreUsecase",
    "GetMobileHomeUsecase",
    "GetMobileSettingsUsecase",
    "GetStoreDetailUsecase",
    "GetStoreScheduleUsecase",
    "ListStoresUsecase",
    "SaveStoreScheduleUsecase",
    "UpdateMobileBusinessHoursUsecase",
    "UpdateMobileTemperatureRangeUsecase",
]
