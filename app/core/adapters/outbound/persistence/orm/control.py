"""`control_policies`/`device_commands` declarative 모델."""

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
    PrimaryKeyConstraint,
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


class DeviceCommandRow(Base):
    """`device_commands` 테이블 — 장치로 발행되는 IR/제어 명령."""

    __tablename__ = "device_commands"
    __table_args__ = (
        Index("ix_device_commands_aircon_created_at", "aircon_id", text("created_at desc")),
        # ACK 를 명령에 맞추는 `find_latest` 의 식 그대로다(20261019_0001) — 쿼리가 키를
        # 바인드 파라미터로 내보내면 식이 달라져 못 탄다. 표현식엔 라벨이 없어 이름을 손으로 적는다.
        Index("ix_device_commands_hub_mqtt_cmd_id", "hub_id", text("(payload ->> 'mqtt_cmd_id')")),
        Index("ix_device_commands_hub_cmd_id", "hub_id", "cmd_id"),
        # 와치독이 1분마다 안 나간 명령을 고른다(`find_unsent`, 20261107_0001). PENDING 은 금방 빠지는
        # 상태라 인덱스가 작다. 쿼리도 조건을 값으로 적어야 탄다.
        Index(
            "ix_device_commands_pending_created_at",
            "created_at",
            postgresql_where=text("status = 'PENDING'"),
        ),
        # 이번 틱 명령 조회(`find_scheduled_since`)가 `aircon_id IN (…) AND tick_at >= …` 로 읽는다
        # (20261205_0001). 틱이 찍힌 자동 명령만 담는다.
        Index(
            "ix_device_commands_aircon_tick_at",
            "aircon_id",
            "tick_at",
            postgresql_where=text("tick_at is not null"),
        ),
        # 시간 칸이 기본 키에 있어야 하이퍼테이블이 된다(20261103_0001).
        PrimaryKeyConstraint("id", "created_at", name="pk_device_commands"),
        CheckConstraint(
            "command_type IN ('IR_SEND', 'IR_TIMING', 'SET_INTERVAL', 'NODE_RESET', 'TEST', 'HUB_STATUS',"
            " 'SET_PROTOCOL', 'HUB_RESTART', 'SET_WHITELIST')",
            name="ck_device_commands_command_type",
        ),
        CheckConstraint(
            "cmd_id IS NULL OR cmd_id BETWEEN 1 AND 65535", name="ck_device_commands_cmd_id_range"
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
        CheckConstraint(
            "source != 'MANUAL' or member_id is not null", name="ck_device_commands_manual_source"
        ),
        CheckConstraint(
            "command_type not in ('IR_SEND', 'IR_TIMING') or aircon_id is not null",
            name="ck_device_commands_ir_target",
        ),
        CheckConstraint(
            "command_type not in ('SET_INTERVAL', 'NODE_RESET', 'TEST', 'SET_PROTOCOL') or node_id is not null",
            name="ck_device_commands_node_target",
        ),
        CheckConstraint(
            "command_type not in ('HUB_STATUS', 'HUB_RESTART', 'SET_WHITELIST') or hub_id is not null",
            name="ck_device_commands_hub_target",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column()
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
    cmd_id: Mapped[Optional[int]] = mapped_column(Integer, default=None)
    tick_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    store_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("stores.id"), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
