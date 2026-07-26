"""`control_policies`/`dashboard_ac_control_requests`/`control_decisions`/`device_commands`
declarative 모델.

- ControlDecisionRow을 경량 `table()` 핸들이 아니라 정식 엔티티로 매핑하는 이유 = auth dev seed가
  `control_decisions`에 upsert하기 때문(`dev_seed.py`의 `pg_insert(ControlDecisionRow)`).
- FK: `*.store_id → stores.id`는 `orm/store.py`, `*.aircon_id → aircons.id`는 `orm/device.py`가
  매핑한다 — 크로스파일이지만 같은 `Base.metadata`를 공유해 해소된다(패키지 `__init__`이 전
  서브모듈을 import하므로 어느 모듈만 import해도 등록 순서가 보장된다).
- 🚨 **JSONB 컬럼(`ControlPolicyRow.parameters`·`DashboardAcControlRequestRow.payload`·
  `DeviceCommandRow.payload`·`ControlDecisionRow.reasoning`)에 `MutableDict.as_mutable(...)`을
  쓰지 않는다 — 값 전체를 재할당하는 것을 전제한다.**
  즉 `obj.payload["k"] = v` 같은 **in-place 변경은 dirty로 잡히지 않아 UPDATE가 발행되지 않는다.**
  실제 위험: `mark_dashboard_device_command_sent`가 `payload.mqtt_cmd_id`만 부분갱신하는데,
  이걸 ORM으로 옮기며 in-place로 쓰면 status/sent_at은 반영되고 **`mqtt_cmd_id`만 조용히 유실**된다
  → ACK 매칭(`command_logs.cmd_id`)이 끊겨 명령이 영원히 PENDING처럼 보인다. 예외도 로그도 없다.
  부분갱신은 반드시 **DB 표현식**(`func.jsonb_set`/`func.to_jsonb`)으로 하라.
  (현재 그 메서드는 아직 `postgres_device_command_repository.py`에 raw `text()`의
  `jsonb_set`으로 남아 있다 — ORM 이관은 미완.)
- DB CHECK/부분 UNIQUE 제약을 `__table_args__`에 미러링한다(D25 — ORM이 스키마 진실원).
- `relationship()` 없음.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.adapters.outbound.persistence.orm.base import Base


class ControlPolicyRow(Base):
    """`control_policies` 테이블 — 매장/에어컨별 제어 정책."""

    __tablename__ = "control_policies"
    __table_args__ = (
        Index(
            "uq_control_policies_active_store_default",
            "store_id",
            unique=True,
            postgresql_where=text("aircon_id is null and status = 'ACTIVE'"),
        ),
        Index(
            "uq_control_policies_active_aircon",
            "aircon_id",
            unique=True,
            postgresql_where=text("aircon_id is not null and status = 'ACTIVE'"),
        ),
        CheckConstraint("mode IN ('AUTO_CONTROL', 'MONITOR_ONLY')", name="ck_control_policies_mode"),
        CheckConstraint(
            "status IN ('ACTIVE', 'INACTIVE', 'ARCHIVED')",
            name="ck_control_policies_status",
        ),
        CheckConstraint(
            "min_target_temp <= default_target_temp and default_target_temp <= max_target_temp",
            name="ck_control_policies_temp_order",
        ),
        CheckConstraint("temperature_deadband_c > 0", name="ck_control_policies_deadband"),
        CheckConstraint("min_command_interval_seconds >= 0", name="ck_control_policies_min_interval"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    aircon_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("aircons.id"), default=None)
    name: Mapped[str] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(Text, server_default=text("'AUTO_CONTROL'"))
    status: Mapped[str] = mapped_column(Text, server_default=text("'ACTIVE'"))
    min_target_temp: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    max_target_temp: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    default_target_temp: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    temperature_deadband_c: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    min_command_interval_seconds: Mapped[int] = mapped_column(Integer)
    business_hours_only: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    parameters: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DashboardAcControlRequestRow(Base):
    """`dashboard_ac_control_requests` 테이블 — 대시보드 수동 제어 요청 기록."""

    __tablename__ = "dashboard_ac_control_requests"
    __table_args__ = (
        Index(
            "ix_dashboard_ac_control_requests_store_created_at",
            "store_id",
            text("created_at desc"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    aircon_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("aircons.id"))
    member_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("members.id"))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ControlDecisionRow(Base):
    """`control_decisions` 테이블 — 제어 틱마다 남기는 판단 이력.

    auth dev seed가 이 테이블에 쓰기 때문에 함께 매핑한다(위 모듈 docstring 참조).
    """

    __tablename__ = "control_decisions"
    __table_args__ = (
        Index("ix_control_decisions_aircon_cycle_at", "aircon_id", text("cycle_at desc")),
        CheckConstraint(
            "input_humidity is null or input_humidity between 0 and 100",
            name="ck_control_decisions_input_humidity",
        ),
        CheckConstraint(
            "decided_action IN ('MAINTAIN', 'COOL_ON', 'COOL_OFF', 'FAN_ONLY', 'HEAT_ON', 'ADJUST_TEMP')",
            name="ck_control_decisions_action",
        ),
        CheckConstraint(
            "decided_action != 'ADJUST_TEMP' or decided_temp is not null",
            name="ck_control_decisions_decided_temp",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    aircon_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("aircons.id"))
    policy_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("control_policies.id"))
    cycle_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    input_indoor_temp: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    input_outdoor_temp: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2), default=None)
    input_humidity: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2), default=None)
    target_temp: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    decided_action: Mapped[str] = mapped_column(Text)
    decided_temp: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2), default=None)
    reasoning: Mapped[dict[str, Any]] = mapped_column(JSONB)
    command_issued: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DeviceCommandRow(Base):
    """`device_commands` 테이블 — 장치로 발행되는 IR/제어 명령."""

    __tablename__ = "device_commands"
    __table_args__ = (
        Index("ix_device_commands_decision_id", "decision_id"),
        Index("ix_device_commands_aircon_created_at", "aircon_id", text("created_at desc")),
        CheckConstraint(
            "command_type IN ('IR_SEND', 'IR_TIMING', 'SET_INTERVAL', 'RESET_NODE', 'TEST', 'HUB_STATUS')",
            name="ck_device_commands_command_type",
        ),
        CheckConstraint("source IN ('AUTO', 'MANUAL', 'SYSTEM')", name="ck_device_commands_source"),
        CheckConstraint(
            "status IN ('PENDING', 'SENT', 'ACKED', 'FAILED', 'EXPIRED')",
            name="ck_device_commands_status",
        ),
        CheckConstraint(
            "status not in ('SENT', 'ACKED') or sent_at is not null",
            name="ck_device_commands_sent_at",
        ),
        CheckConstraint("status != 'ACKED' or acked_at is not null", name="ck_device_commands_acked_at"),
        CheckConstraint("source != 'AUTO' or decision_id is not null", name="ck_device_commands_auto_source"),
        CheckConstraint(
            "source != 'MANUAL' or member_id is not null", name="ck_device_commands_manual_source"
        ),
        CheckConstraint(
            "command_type not in ('IR_SEND', 'IR_TIMING') or aircon_id is not null",
            name="ck_device_commands_ir_target",
        ),
        CheckConstraint(
            "command_type not in ('SET_INTERVAL', 'RESET_NODE', 'TEST') or node_id is not null",
            name="ck_device_commands_node_target",
        ),
        CheckConstraint(
            "command_type != 'HUB_STATUS' or hub_id is not null",
            name="ck_device_commands_hub_target",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    decision_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("control_decisions.id"), default=None)
    aircon_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("aircons.id"), default=None)
    node_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("nodes.id"), default=None)
    hub_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("hubs.id"), default=None)
    member_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("members.id"), default=None)
    command_type: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    source: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'PENDING'"))
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    acked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    error_message: Mapped[Optional[str]] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
