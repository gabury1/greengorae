"""`aircons`/`hubs`/`nodes` declarative 모델.

- FK: `NodeRow.aircon_id → aircons.id`, `NodeRow.hub_id → hubs.id` 유지(AirconRow/HubRow 둘 다
  이 파일 안에서 함께 매핑돼 같은 Base.metadata에서 즉시 해소).
- `AirconRow.store_id`/`HubRow.store_id`에는 FK를 붙이지 않는다 — 이미 수렴한 이 파일에
  store FK를 소급 추가하지 않는다(최소 변경 — DB FK는 마이그레이션이 보장).
- DB CHECK/부분 UNIQUE/UNIQUE 제약은 ORM에 미러링하지 않는다(DB가 강제 — 중복 선언은
  2번째 진실원). 컬럼 타입/nullable/server_default만 맞춘다.
- `relationship()` 없음 — device graph read는 raw 유지.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Numeric, Text, func, text
from sqlalchemy.dialects.postgresql import DOUBLE_PRECISION
from sqlalchemy.orm import Mapped, mapped_column

from app.core.adapters.outbound.persistence.orm.base import Base


class AirconRow(Base):
    """`aircons` 테이블 — 에어컨 장치."""

    __tablename__ = "aircons"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    store_id: Mapped[uuid.UUID]  # stores 미매핑 — 모듈 docstring 참조
    name: Mapped[str] = mapped_column(Text)
    brand: Mapped[str] = mapped_column(Text)
    protocol: Mapped[str] = mapped_column(Text)
    model: Mapped[Optional[str]] = mapped_column(Text, default=None)
    rated_kw: Mapped[Optional[Decimal]] = mapped_column(Numeric(10, 2), default=None)
    install_location: Mapped[Optional[str]] = mapped_column(Text, default=None)
    status: Mapped[str] = mapped_column(Text, server_default=text("'ACTIVE'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HubRow(Base):
    """`hubs` 테이블 — 매장 게이트웨이(ESP32) 장치."""

    __tablename__ = "hubs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    # store_id: 매장 배정 전 MQTT 연결이 먼저 온다(20260608_0001) — nullable.
    store_id: Mapped[Optional[uuid.UUID]] = mapped_column(default=None)  # stores 미매핑
    name: Mapped[str] = mapped_column(Text)
    mac_address: Mapped[str] = mapped_column(Text)
    firmware_version: Mapped[str] = mapped_column(Text)
    ip_address: Mapped[Optional[str]] = mapped_column(Text, default=None)
    status: Mapped[str] = mapped_column(Text, server_default=text("'PROVISIONING'"))
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NodeRow(Base):
    """`nodes` 테이블 — 허브에 붙는 센서/IR 노드."""

    __tablename__ = "nodes"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    # aircon_id: 노드가 허브에 먼저 붙고 에어컨 페어링은 나중(20260608_0001) — nullable.
    aircon_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("aircons.id"), default=None)
    hub_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("hubs.id"))
    name: Mapped[Optional[str]] = mapped_column(Text, default=None)
    mac_address: Mapped[str] = mapped_column(Text)
    node_type: Mapped[str] = mapped_column(Text)
    firmware_version: Mapped[str] = mapped_column(Text)
    install_location: Mapped[Optional[str]] = mapped_column(Text, default=None)
    install_note: Mapped[Optional[str]] = mapped_column(Text, default=None)
    status: Mapped[str] = mapped_column(Text, server_default=text("'PROVISIONING'"))
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # TG-159(20260705_0002): 존(센서)별 목표온도 오프셋(℃). DOUBLE PRECISION,
    # NOT NULL server_default 0 — 기존 행은 무회귀(base 그대로).
    setpoint_offset: Mapped[float] = mapped_column(DOUBLE_PRECISION(), server_default=text("0"))
