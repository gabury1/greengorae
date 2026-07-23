"""ORM 파운데이션 패키지 — SQLAlchemy 2.0 declarative 엔티티가 사는 곳.

outbound 어댑터 내부 구현 디테일이며, 포트/도메인/inbound 어디서도 import하지 않는다.

공통 `Base`(base.py) 위 테이블→파일 슬라이스 맵:
- `member.py` — `members`/`memberships`
- `auth.py` — `refresh_tokens`
- `invitation.py` — `store_invitations`
- `device.py` — `aircons`/`hubs`/`nodes`
- `store.py` — `stores`
- `work_order.py` — `work_orders`/`work_order_devices`
- `control.py` — `control_policies`/`dashboard_ac_control_requests`/
  `control_decisions`/`device_commands`
- `telemetry.py` — `sensor_readings`/`runtime.sensor_reports`/`runtime.command_logs`
- `feedback.py` — `comfort_feedback`

각 엔티티를 여기서 재노출하므로 이 패키지 import만으로 전 테이블이
`Base.metadata`에 등록된다(하위 모듈 import 순서 무관).
"""

from app.core.adapters.outbound.persistence.orm.auth import RefreshToken
from app.core.adapters.outbound.persistence.orm.base import Base
from app.core.adapters.outbound.persistence.orm.member import Member, Membership
from app.core.adapters.outbound.persistence.orm.invitation import StoreInvitation
from app.core.adapters.outbound.persistence.orm.device import Aircon, Hub, Node
from app.core.adapters.outbound.persistence.orm.store import Store
from app.core.adapters.outbound.persistence.orm.control import (
    ControlDecision,
    ControlPolicy,
    DashboardAcControlRequest,
    DeviceCommand,
)
from app.core.adapters.outbound.persistence.orm.telemetry import (
    CommandLog,
    SensorReading,
    SensorReport,
)
from app.core.adapters.outbound.persistence.orm.feedback import ComfortFeedback
from app.core.adapters.outbound.persistence.orm.work_order import WorkOrder, WorkOrderDevice

__all__ = [
    "Base",
    "Member",
    "Membership",
    "RefreshToken",
    "StoreInvitation",
    "Aircon",
    "Hub",
    "Node",
    "Store",
    "ControlPolicy",
    "ComfortFeedback",
    "DashboardAcControlRequest",
    "ControlDecision",
    "DeviceCommand",
    "SensorReading",
    "SensorReport",
    "CommandLog",
    "WorkOrder",
    "WorkOrderDevice",
]
