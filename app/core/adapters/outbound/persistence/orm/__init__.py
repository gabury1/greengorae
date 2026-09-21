"""ORM 파운데이션 패키지 — SQLAlchemy 2.0 declarative 엔티티가 사는 곳."""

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
