"""`stores`/`control_policies`/`comfort_feedback`/`dashboard_ac_control_requests`/
`control_decisions`/`device_commands`/`sensor_readings`/`runtime.sensor_reports`/
`runtime.command_logs` declarative 모델.

- Store가 이 파일에서 처음 매핑돼, 다른 파일의 `*.store_id → stores.id` FK가 해소된다.
- ControlDecision을 함께 매핑하는 이유 = auth dev seed가 control_decisions에 upsert하기 때문
  (경량 table() 핸들 대신 정식 엔티티 사용). FK 타깃도 같은 Base.metadata에서 해소.
- FK 정책: 이 파일 안에서 매핑되는 테이블(stores/control_policies/control_decisions)로의
  FK와 orm/device.py(aircons/hubs/nodes)·orm/member.py(members)로의 크로스파일 FK는 같은
  Base.metadata 공유로 해소된다. 단, 역방향으로 이미 수렴한 orm/device.py의
  `Aircon.store_id`/`Hub.store_id`에 store FK를 소급 추가하지 않는다(최소 변경 —
  DB FK는 마이그레이션이 보장). `DeviceCommand.decision_id → control_decisions.id`도
  ControlDecision을 여기서 매핑하므로 붙인다.
- JSONB 컬럼(`Store.business_hours`/`schedule`, `ControlPolicy.parameters`,
  `DashboardAcControlRequest.payload`, `DeviceCommand.payload`,
  `ControlDecision.reasoning`, `SensorReading.extra`)은 값 전체 재할당이라
  `MutableDict.as_mutable(...)`이 불필요. 예외로 `mark_dashboard_device_command_sent`의
  부분갱신은 in-place mutate가 아니라 DB 표현식(`func.jsonb_set`/`func.to_jsonb`)으로,
  단 `text()` 문자열이 아니라 ORM `update()` Core 구문으로 표현해 select()-only를 지킨다.
- DB CHECK/부분 UNIQUE 제약은 ORM에 미러링하지 않는다(DB가 강제 — 중복 선언은 2번째
  진실원). 컬럼 타입/nullable/server_default만 맞춘다.
- `relationship()` 없음.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, Numeric, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.adapters.outbound.persistence.orm.base import Base

# 20260703_0001의 stores.schedule 기본값(JSONB) — 손작성 마이그레이션과
# 문자 그대로 lockstep(R1). 코드에서 이 값에 의존하지 않는다(create_store는
# schedule을 세팅하지 않고 DB server_default에 맡긴다) — 문서화 목적.
_STORE_SCHEDULE_SERVER_DEFAULT = (
    """'{"operating": {"hours": [], "special_days": [], "closed_on_holidays": false}, """
    """"temperature": {"default_c": 24.0, "peaks": []}}'::jsonb"""
)


class Store(Base):
    """`stores` 테이블 — 매장. 이 파일에서 최초 매핑(위 모듈 docstring 참조)."""

    __tablename__ = "stores"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    address: Mapped[str] = mapped_column(Text)
    region: Mapped[str] = mapped_column(Text)
    store_type: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'ONBOARDING'"))
    floor_area_m2: Mapped[Optional[Decimal]] = mapped_column(Numeric(10, 2), default=None)
    aircon_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    business_hours: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB, default=None)
    schedule: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text(_STORE_SCHEDULE_SERVER_DEFAULT)
    )
    last_occupied: Mapped[Optional[bool]] = mapped_column(Boolean, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ControlPolicy(Base):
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


class ComfortFeedback(Base):
    """`comfort_feedback` 테이블 — 손님 쾌적도 피드백(추워요/더워요/일시정지)."""

    __tablename__ = "comfort_feedback"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    member_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("members.id"))
    feedback_type: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DashboardAcControlRequest(Base):
    """`dashboard_ac_control_requests` 테이블 — 대시보드 수동 제어 요청 기록."""

    __tablename__ = "dashboard_ac_control_requests"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    aircon_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("aircons.id"))
    member_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("members.id"))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ControlDecision(Base):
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


class DeviceCommand(Base):
    """`device_commands` 테이블 — 장치로 발행되는 IR/제어 명령."""

    __tablename__ = "device_commands"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    decision_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("control_decisions.id"), default=None
    )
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


class SensorReading(Base):
    """`sensor_readings` 테이블 — 노드 센서 원측정값. PK는 (measured_at, id) 복합."""

    __tablename__ = "sensor_readings"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    measured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    node_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("nodes.id"))
    temperature: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    humidity: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2), default=None)
    extra: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SensorReport(Base):
    """`runtime.sensor_reports` 테이블 — 허브가 올리는 원본 센서 리포트 로그."""

    __tablename__ = "sensor_reports"
    __table_args__ = {"schema": "runtime"}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    hub_id: Mapped[str] = mapped_column(Text)
    node_id: Mapped[str] = mapped_column(Text)
    node_type: Mapped[str] = mapped_column(Text)
    temperature: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2), default=None)
    humidity: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2), default=None)
    lux: Mapped[Optional[Decimal]] = mapped_column(Numeric(10, 2), default=None)
    battery_voltage: Mapped[Optional[Decimal]] = mapped_column(Numeric(10, 3), default=None)
    ble_rssi: Mapped[Optional[int]] = mapped_column(Integer, default=None)
    wifi_rssi: Mapped[Optional[int]] = mapped_column(Integer, default=None)
    free_heap: Mapped[Optional[int]] = mapped_column(Integer, default=None)
    uptime_ms: Mapped[Optional[int]] = mapped_column(BigInteger, default=None)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CommandLog(Base):
    """`runtime.command_logs` 테이블 — 허브로 보낸 MQTT 명령 ACK 추적 로그."""

    __tablename__ = "command_logs"
    __table_args__ = {"schema": "runtime"}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    cmd_id: Mapped[int] = mapped_column(Integer)
    hub_id: Mapped[str] = mapped_column(Text)
    target: Mapped[str] = mapped_column(Text)
    type: Mapped[str] = mapped_column(Text)
    payload: Mapped[str] = mapped_column(Text, server_default=text("''"))
    status: Mapped[str] = mapped_column(Text, server_default=text("'pending'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    acked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
