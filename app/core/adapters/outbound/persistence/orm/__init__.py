"""ORM 파운데이션 패키지 (O0-4).

이 패키지(`app.core.adapters.outbound.persistence.orm`)는 SQLAlchemy 2.0 declarative
엔티티가 사는 곳이다 — outbound 어댑터 내부 구현 디테일이며, 포트/도메인/
inbound 어디서도 이 패키지를 import하지 않는다(07-ORM-전환-설계.md §4-2).

공통 `Base`(base.py) 위에 테이블별 declarative 모델이 슬라이스 단위로 올라간다:
- `dashboard_user.py` (O3) — `members`/`memberships`
- `auth.py` (O5) — `refresh_tokens`/`store_invitations`
- `device.py` (O4) — `aircons`/`hubs`/`nodes`
- `store.py` (O6) — `stores`/`control_policies`/`comfort_feedback`/
  `dashboard_ac_control_requests`/`control_decisions`/`device_commands`/
  `sensor_readings`/`runtime.sensor_reports`/`runtime.command_logs`

여기서 각 엔티티를 재노출(export)하면 이 패키지 import만으로 모든 테이블이
`Base.metadata`에 등록된다(어느 하위 모듈을 먼저 import하든 등록 순서 무관).
"""

from app.core.adapters.outbound.persistence.orm.auth import RefreshToken, StoreInvitation
from app.core.adapters.outbound.persistence.orm.base import Base
from app.core.adapters.outbound.persistence.orm.dashboard_user import Member, Membership
from app.core.adapters.outbound.persistence.orm.device import Aircon, Hub, Node
from app.core.adapters.outbound.persistence.orm.store import (
    CommandLog,
    ComfortFeedback,
    ControlDecision,
    ControlPolicy,
    DashboardAcControlRequest,
    DeviceCommand,
    SensorReading,
    SensorReport,
    Store,
)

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
]
