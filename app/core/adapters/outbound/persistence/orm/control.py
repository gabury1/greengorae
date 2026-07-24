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
  (현재 그 메서드는 아직 `postgres_repo.py`에 raw `text()`의 `jsonb_set`으로 남아 있다 — ORM 이관은 미완.)
- DB CHECK/부분 UNIQUE 제약은 ORM에 미러링하지 않는다(DB가 강제 — 중복 선언은 2번째 진실원).
  컬럼 타입/nullable/server_default만 맞춘다.
- `relationship()` 없음.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, Numeric, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.adapters.outbound.persistence.orm.base import Base


class ControlPolicyRow(Base):
    """`control_policies` 테이블 — 매장/에어컨별 제어 정책."""

    __tablename__ = "control_policies"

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
