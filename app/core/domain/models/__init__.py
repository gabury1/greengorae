"""domain/models 패키지의 공개 표면(barrel export).

목적: 흩어진 도메인 모델 모듈을 `app.core.domain.models`에서 한 번에 꺼내 쓰게 모아 준다.
핵심책임: 하위 모듈의 엔티티/값객체를 재노출하고 `__all__`로 공개 API 경계를 명시한다.
주요 협력자: 같은 도메인 패키지의 하위 도메인 폴더들(store, device, control, member,
    feedback, telemetry, ops, auth)과 남은 평면 모듈(record, dashboard)
    — 외부 포트/어댑터/프레임워크는 쓰지 않는다.
비고: 순수 집약 파일이라 런타임 로직·부작용이 없다. `__all__`은 `import *` 노출 범위와
    공개 계약을 정하는 것이지 위 import 자체를 제한하지 않는다(그래서 목록에 없는 이름도 임포트는 됨).
"""

from app.core.domain.models.store.values.schedule import (
    OperatingHourGroup,
    OperatingSchedule,
    PeakPeriod,
    ScheduleState,
    SpecialDay,
    StoreSchedule,
    TemperatureSchedule,
)
from app.core.domain.models.control.values.control_override import ControlOverride
from app.core.domain.models.record import SensorReportRecord, CommandLog
from app.core.domain.models.member.member import Member
from app.core.domain.models.member.membership import Membership
from app.core.domain.models.member.refresh_token import RefreshToken
from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.domain.models.device.values.command import Command, CommandEnvelope
from app.core.domain.models.device.values.sensor_report import SensorReport
from app.core.domain.models.telemetry.sensor_reading import SensorReading
from app.core.domain.models.control.control_decision import ControlDecision
from app.core.domain.models.control.device_command import DeviceCommand
from app.core.domain.models.feedback.comfort_feedback import ComfortFeedback
from app.core.domain.models.dashboard import (
    DashboardManualControlResult,
    DashboardSavingsEstimate,
)
from app.core.domain.models.control.values.temperature_range import TemperatureRange

# NOTE: __all__ 은 `from ...models import *`의 공개 계약이다 — 위 import 목록과 별개 관리이니
#   모델 추가/삭제 시 둘(import·__all__)을 함께 맞출 것.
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
    "Aircon",
    "Command",
    "CommandEnvelope",
    "Hub",
    "Node",
    "SensorReport",
    "SensorReading",
    "ControlDecision",
    "DeviceCommand",
    "ComfortFeedback",
    "DashboardManualControlResult",
    "DashboardSavingsEstimate",
    "TemperatureRange",
]
