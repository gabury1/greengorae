"""`sensor_readings`/`runtime.sensor_reports`/`runtime.command_logs` declarative 모델.

- `sensor_reports`·`command_logs`는 **`runtime` 스키마**다(`public` 아님). 존재 확인·조회 시
  스키마를 빼먹으면 "없는 테이블"로 판정된다.
- FK: `*.node_id → nodes.id` 등은 `orm/device.py`가 매핑한다 — 크로스파일이지만 같은
  `Base.metadata` 공유로 해소된다.
- 🚨 **JSONB 컬럼(`SensorReadingRow.extra`)에 `MutableDict.as_mutable(...)`을 쓰지 않는다** —
  값 전체 재할당 전제다. `obj.extra["k"] = v` 같은 **in-place 변경은 dirty로 안 잡혀 UPDATE가
  발행되지 않는다.** 부분갱신이 필요하면 DB 표현식(`func.jsonb_set`)으로 하라.
- DB CHECK/부분 UNIQUE 제약·인덱스를 `__table_args__`에 미러링한다(D25 — ORM이 스키마
  진실원).
- `relationship()` 없음.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import (
    BigInteger,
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


class SensorReadingRow(Base):
    """`sensor_readings` 테이블 — 노드 센서 원측정값. PK는 (measured_at, id) 복합."""

    __tablename__ = "sensor_readings"
    __table_args__ = (
        # 컬럼 선언 순서가 아니라 이 제약이 PK 컬럼 순서(measured_at, id)를 못박는다 —
        # hypertable 파티션 키인 measured_at이 앞이어야 DB와 일치한다(D-decisions:211).
        # 컬럼 선언 순서에 맡기면 이 순서가 조용히 뒤집힐 수 있다(과거 사고 원인).
        PrimaryKeyConstraint("measured_at", "id", name="pk_sensor_readings"),
        Index("ix_sensor_readings_node_measured_at", "node_id", text("measured_at desc")),
        CheckConstraint("humidity is null or humidity between 0 and 100", name="ck_sensor_readings_humidity"),
    )

    id: Mapped[uuid.UUID] = mapped_column()
    measured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    node_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("nodes.id"))
    temperature: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    humidity: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2), default=None)
    extra: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SensorReportRow(Base):
    """`runtime.sensor_reports` 테이블 — 허브가 올리는 원본 센서 리포트 로그."""

    __tablename__ = "sensor_reports"
    __table_args__ = (
        # naming_convention의 "pk_%(table_name)s"는 스키마를 모른다 — runtime 스키마
        # 테이블은 DB가 "pk_runtime_<table>"로 이미 명명해둬 명시하지 않으면 어긋난다.
        PrimaryKeyConstraint("id", name="pk_runtime_sensor_reports"),
        Index("ix_runtime_sensor_reports_node_id", "node_id", "id"),
        Index("ix_runtime_sensor_reports_hub_id", "hub_id"),
        CheckConstraint(
            "humidity is null or humidity between 0 and 100",
            name="ck_runtime_sensor_reports_humidity",
        ),
        {"schema": "runtime"},
    )

    id: Mapped[int] = mapped_column(BigInteger)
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


class CommandLogRow(Base):
    """`runtime.command_logs` 테이블 — 허브로 보낸 MQTT 명령 ACK 추적 로그."""

    __tablename__ = "command_logs"
    __table_args__ = (
        # 위 SensorReportRow와 같은 이유 — runtime 스키마 PK는 "pk_runtime_<table>".
        PrimaryKeyConstraint("id", name="pk_runtime_command_logs"),
        Index("ix_runtime_command_logs_hub_id", "hub_id", "id"),
        Index("ix_runtime_command_logs_ack", "hub_id", "cmd_id", "status"),
        Index(
            "uq_runtime_command_logs_pending_ack_key",
            "hub_id",
            "cmd_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        CheckConstraint(
            "status IN ('pending', 'success', 'fail', 'timeout')",
            name="ck_runtime_command_logs_status",
        ),
        {"schema": "runtime"},
    )

    id: Mapped[int] = mapped_column(BigInteger)
    cmd_id: Mapped[int] = mapped_column(Integer)
    hub_id: Mapped[str] = mapped_column(Text)
    target: Mapped[str] = mapped_column(Text)
    type: Mapped[str] = mapped_column(Text)
    payload: Mapped[str] = mapped_column(Text, server_default=text("''"))
    status: Mapped[str] = mapped_column(Text, server_default=text("'pending'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    acked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
