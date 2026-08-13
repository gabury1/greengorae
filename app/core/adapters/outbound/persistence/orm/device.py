"""`aircons`/`hubs`/`nodes` declarative 모델.

- FK: `NodeRow.aircon_id → aircons.id`, `NodeRow.hub_id → hubs.id` 유지(AirconRow/HubRow 둘 다
  이 파일 안에서 함께 매핑돼 같은 Base.metadata에서 즉시 해소). `AirconRow.store_id →
  stores.id`·`HubRow.store_id → stores.id`도 D25로 ORM에 선언한다(orm/store.py가 StoreRow를
  매핑한 뒤에야 해소되는 크로스파일 FK — 문자열 대상이라 import 순서 무관, sorted_tables
  정렬 시점엔 배럴이 전 엔티티 등록을 보장).
- DB CHECK/부분 UNIQUE/UNIQUE 제약을 `__table_args__`에 미러링한다(D25 — ORM이
  스키마 진실원).
- `relationship()` 없음 — device graph read는 raw 유지.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import DOUBLE_PRECISION
from sqlalchemy.orm import Mapped, mapped_column

from app.core.adapters.outbound.persistence.orm.base import Base


class AirconRow(Base):
    """`aircons` 테이블 — 에어컨 장치."""

    __tablename__ = "aircons"
    __table_args__ = (
        UniqueConstraint("store_id", "name", name="uq_aircons_store_id_name"),
        CheckConstraint("rated_kw is null or rated_kw > 0", name="ck_aircons_rated_kw"),
        CheckConstraint("status IN ('ACTIVE', 'INACTIVE', 'MAINTENANCE')", name="ck_aircons_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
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
    __table_args__ = (
        UniqueConstraint("mac_address", name="uq_hubs_mac_address"),
        CheckConstraint("status IN ('ONLINE', 'OFFLINE', 'PROVISIONING')", name="ck_hubs_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    # store_id: 매장 배정 전 MQTT 연결이 먼저 온다(20260608_0001) — nullable.
    store_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("stores.id"), default=None)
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
    __table_args__ = (
        UniqueConstraint("mac_address", name="uq_nodes_mac_address"),
        Index(
            "uq_nodes_active_aircon_type",
            "aircon_id",
            "node_type",
            unique=True,
            postgresql_where=text("aircon_id is not null and status in ('ONLINE', 'PROVISIONING')"),
        ),
        CheckConstraint("node_type IN ('SENSOR_NODE', 'IR_NODE')", name="ck_nodes_node_type"),
        CheckConstraint("status IN ('ONLINE', 'OFFLINE', 'PROVISIONING')", name="ck_nodes_status"),
    )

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
