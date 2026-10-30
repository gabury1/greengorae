"""`sensor_readings`/`runtime.sensor_reports`/`runtime.command_logs` declarative 모델."""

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
        # 최신값 조회의 정렬(`measured_at desc, id desc`)을 끝까지 담는다 — `id` 가 빠지면 플래너가
        # 정렬이 딱 맞는 PK 를 역방향으로 훑는 쪽을 고를 수 있다(20261019_0001).
        Index("ix_sensor_readings_node_measured_at", "node_id", text("measured_at desc"), text("id desc")),
        # 같은 보고가 두 번 와도 한 행만 남긴다 — 저장 워커가 `ON CONFLICT DO NOTHING` 으로 쓴다(20261030_0001).
        Index("uq_sensor_readings_node_measured_at", "node_id", "measured_at", unique=True),
        # 존 축 기간 조회(존의 기록을 시간 역순으로)를 위한 인덱스다(20261002_0001). 존을
        # 지울 때 귀속을 푸는 UPDATE 도 앞머리 `zone_id` 로 이 인덱스를 탈 수 있다 — 다만
        # 그 존의 행이 테이블 대부분이면 순차 스캔이 더 싸서 플래너가 그쪽을 고를 수 있다.
        Index("ix_sensor_readings_zone_measured_at", "zone_id", text("measured_at desc")),
        CheckConstraint("humidity is null or humidity between 0 and 100", name="ck_sensor_readings_humidity"),
    )

    id: Mapped[uuid.UUID] = mapped_column()
    measured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    node_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("nodes.id"))
    # zone_id: 저장 순간 그 노드가 속한 존 — nullable(20261002_0001). 에어컨에 안 물린
    # 노드의 리딩도 저장하므로 NULL 이 정상 상태다. 존이 지워지면 존 삭제 슬롯이 이 칸만
    # 비우고 행은 남긴다 — `node_id` 로 계속 읽히는 측정 원본이다.
    zone_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("zones.id"), default=None)
    temperature: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    humidity: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2), default=None)
    extra: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB, default=None)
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
