"""ORM 파운데이션 패키지 — SQLAlchemy 2.0 declarative 엔티티가 사는 곳.

outbound 어댑터 내부 구현 디테일이며, 포트/도메인/inbound 어디서도 import하지 않는다.

공통 `Base`(base.py) 위 테이블→파일 슬라이스 맵:
- `member.py` — `members`/`memberships`
- `auth.py` — `refresh_tokens`
- `invitation.py` — `store_invitations`
- `device.py` — `devices`/`aircons`/`hubs`/`nodes`
- `store.py` — `stores`
- `zone.py` — `zones`
- `zone_schedule.py` — `zone_schedules`
- `zone_operation_mode.py` — `zone_operation_modes`
- `zone_schedule_change.py` — `zone_schedule_changes`
- `work_order.py` — `work_orders`/`work_order_devices`
- `control.py` — `control_policies`/`device_commands`
- `telemetry.py` — `sensor_readings`/`runtime.sensor_reports`/`runtime.command_logs`
- `feedback.py` — `comfort_feedback`

각 엔티티를 여기서 재노출하므로 이 패키지 import만으로 전 테이블이
`Base.metadata`에 등록된다(하위 모듈 import 순서 무관).
"""

from app.core.adapters.outbound.persistence.orm.auth import RefreshTokenRow
from app.core.adapters.outbound.persistence.orm.base import Base
from app.core.adapters.outbound.persistence.orm.member import MemberRow, MembershipRow
from app.core.adapters.outbound.persistence.orm.invitation import StoreInvitationRow
from app.core.adapters.outbound.persistence.orm.device import AirconRow, DeviceRow, HubRow, NodeRow
from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.adapters.outbound.persistence.orm.zone import ZoneRow
from app.core.adapters.outbound.persistence.orm.zone_schedule import ZoneScheduleRow
from app.core.adapters.outbound.persistence.orm.zone_operation_mode import ZoneOperationModeRow
from app.core.adapters.outbound.persistence.orm.zone_schedule_change import ZoneScheduleChangeRow
from app.core.adapters.outbound.persistence.orm.control import (
    ControlPolicyRow,
    DeviceCommandRow,
)
from app.core.adapters.outbound.persistence.orm.telemetry import (
    CommandLogRow,
    SensorReadingRow,
)
from app.core.adapters.outbound.persistence.orm.feedback import ComfortFeedbackRow
from app.core.adapters.outbound.persistence.orm.work_order import WorkOrderRow, WorkOrderDeviceRow

__all__ = [
    "Base",
    "MemberRow",
    "MembershipRow",
    "RefreshTokenRow",
    "StoreInvitationRow",
    "DeviceRow",
    "AirconRow",
    "HubRow",
    "NodeRow",
    "StoreRow",
    "ZoneRow",
    "ZoneScheduleRow",
    "ZoneOperationModeRow",
    "ZoneScheduleChangeRow",
    "ControlPolicyRow",
    "ComfortFeedbackRow",
    "DeviceCommandRow",
    "SensorReadingRow",
    "CommandLogRow",
    "WorkOrderRow",
    "WorkOrderDeviceRow",
]
