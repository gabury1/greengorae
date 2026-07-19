#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Model (모델 패키지 집약/공개 표면)   [폴더: domain/models]
# 왜 이 레이어인가: 이 파일은 로직이 아니라, domain/models 하위의 순수 엔티티/값객체
#   모듈들(schedule·record·member·store·device·composite·reading·control·dashboard·mobile)을
#   한 네임스페이스로 재노출(re-export)하는 패키지 진입점(barrel)이다. 스케줄·기기·센서판독·
#   제어결정·대시보드/모바일 스냅샷 같은 "사업 개념의 핵"을 상위 레이어가 import할 표면을 정의만 한다.
# 의존 규칙: domain은 아무것도(인프라·프레임워크·타 레이어) import하지 않는다 — 오직 자기 자신(domain 내부)만.
# 경계 점검: ✅ 모든 import가 app.core.domain.models.* 즉 domain 내부 형제 모듈뿐 —
#   fastapi/sqlalchemy/ports/adapters/application 참조가 전혀 없어 의존 방향(안쪽 고립)을 지킨다.
#═══════════════════════════════════════════════════════
"""domain/models 패키지의 공개 표면(barrel export).

목적: 흩어진 도메인 모델 모듈을 `app.core.domain.models`에서 한 번에 꺼내 쓰게 모아 준다.
핵심책임: 하위 모듈의 엔티티/값객체를 재노출하고 `__all__`로 공개 API 경계를 명시한다.
주요 협력자: 같은 도메인 패키지의 형제 모듈들(schedule, record, member, store, device,
    composite, reading, control, dashboard, mobile) — 외부 포트/어댑터/프레임워크는 쓰지 않는다.
비고: 순수 집약 파일이라 런타임 로직·부작용이 없다. `__all__`은 `import *` 노출 범위와
    공개 계약을 정하는 것이지 위 import 자체를 제한하지 않는다(그래서 목록에 없는 이름도 임포트는 됨).
"""

from app.core.domain.models.schedule import (
    ControlOverride,
    OperatingHourGroup,
    OperatingSchedule,
    PeakPeriod,
    ScheduleState,
    SpecialDay,
    StoreSchedule,
    TemperatureSchedule,
)
from app.core.domain.models.record import SensorReportRecord, CommandLog
from app.core.domain.models.member import Member, Membership, RefreshToken
from app.core.domain.models.store import Store, StoreInvitation
from app.core.domain.models.device import Aircon, Hub, Node
from app.core.domain.models.composite import AirconWithNodes, HubWithNodes
from app.core.domain.models.reading import SensorReading, DeviceStatusLog, WeatherReading
from app.core.domain.models.control import (
    ControlDecision,
    DeviceCommand,
    ComfortFeedback,
    DashboardAcControlRequest,
)
from app.core.domain.models.dashboard import (
    DashboardAircon,
    DashboardCommandLog,
    DashboardDeviceSummary,
    DashboardHub,
    DashboardMetric,
    DashboardManualControlRecords,
    DashboardManualControlResult,
    DashboardManualControlTarget,
    DashboardNode,
    DashboardPolicySummary,
    DashboardSavingsCandidate,
    DashboardSavingsEstimate,
    DashboardSavingsEstimateInputs,
    DashboardSensorReadingLog,
    DashboardStoreDetail,
    DashboardStoreOwner,
    DashboardStoreSummary,
)
from app.core.domain.models.mobile import (
    MobileHomeSnapshot,
    MobileHomeZoneSnapshot,
    MobileRecentEventSource,
    MobileSettings,
    MobileTemperatureRange,
)

# NOTE: __all__ ⊋/⊊ 위 import 목록이 아니다 — 일부 임포트된 이름(예: DashboardAcControlRequest는
#   있음)과 별개로, 이 목록이 `from ...models import *`의 공개 계약이다. 유지보수 시 둘을 함께 맞출 것.
__all__ = [
    "ControlOverride",
    "OperatingHourGroup",
    "OperatingSchedule",
    "PeakPeriod",
    "ScheduleState",
    "SpecialDay",
    "StoreSchedule",
    "TemperatureSchedule",
    "SensorReportRecord",
    "CommandLog",
    "Member",
    "Membership",
    "RefreshToken",
    "Store",
    "StoreInvitation",
    "Aircon",
    "Hub",
    "Node",
    "AirconWithNodes",
    "HubWithNodes",
    "SensorReading",
    "DeviceStatusLog",
    "WeatherReading",
    "ControlDecision",
    "DeviceCommand",
    "ComfortFeedback",
    "DashboardAcControlRequest",
    "DashboardDeviceSummary",
    "DashboardAircon",
    "DashboardCommandLog",
    "DashboardHub",
    "DashboardMetric",
    "DashboardManualControlRecords",
    "DashboardManualControlResult",
    "DashboardManualControlTarget",
    "DashboardNode",
    "DashboardPolicySummary",
    "DashboardSavingsCandidate",
    "DashboardSavingsEstimate",
    "DashboardSavingsEstimateInputs",
    "DashboardSensorReadingLog",
    "DashboardStoreDetail",
    "DashboardStoreOwner",
    "DashboardStoreSummary",
    "MobileSettings",
    "MobileTemperatureRange",
    "MobileRecentEventSource",
    "MobileHomeSnapshot",
    "MobileHomeZoneSnapshot",
]
