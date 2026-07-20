"""`aircons`/`hubs`/`nodes` declarative 모델 (O4).

근거: 07-ORM-전환-설계.md §4-3(declarative 모델 배치)·§5-1(O1 템플릿 확장)·
§6(device graph read는 raw 유지·relationship 신규 0 — `find_aircons_with_nodes`
/`find_aircon_with_nodes`/`find_hub_with_nodes` (316,509)는 (c) write/identity
미충족으로 raw by policy 확정). 손작성 마이그레이션
(`migrations/versions/20260606_0001_mvp_schema.py:82-148`,
`20260608_0001_nullable_device_fks.py`, `20260705_0002_add_node_setpoint_offset.py`)
의 컬럼·타입·nullable·server_default와 정확히 일치시킨다(R1 드리프트 방지).

## `Aircon.store_id`/`Hub.store_id`에 `ForeignKey(...)`를 안 붙인 이유
O1(`orm/work_order.py`)·O2(`orm/control_override.py`)·O3(`orm/dashboard_user.py`)와
같은 이유로 이 파일은 원본(O4 슬라이스) 그대로 이식한다: 원본 O4는 `stores`가
아직 미매핑일 때 작성돼 `Aircon.store_id`/`Hub.store_id`에 FK를 붙이지 않았다.
`stores`가 O6(`orm/store.py`)에서 매핑된 지금도 이미 수렴한 O4 파일을
소급 수정하지 않는다(§3 최소 변경 규율). DB 레벨 FK
(`fk_aircons_store_id_stores`/`fk_hubs_store_id_stores`)는 이미 마이그레이션이
보장하므로 정합성 손실은 없다.

## `Node.aircon_id → Aircon.id`, `Node.hub_id → Hub.id`는 FK를 유지
`WorkOrderDevice.work_order_id → WorkOrder.id`(O1)·`Membership.member_id →
Member.id`(O3)와 같은 이유: `Aircon`/`Hub` 둘 다 이 파일 안에서 함께
매핑되므로 FK 타깃이 같은 `Base.metadata` 안에서 즉시 해소된다.

## CHECK 제약/부분 UNIQUE/UNIQUE는 ORM에 안 옮긴다
`ck_aircons_status`·`ck_aircons_rated_kw`·`uq_aircons_store_id_name`·
`ck_hubs_status`·`uq_hubs_mac_address`·`ck_nodes_node_type`·`ck_nodes_status`·
`uq_nodes_mac_address`·부분 UNIQUE 인덱스(`uq_nodes_active_aircon_type`)는
DB가 이미 강제한다. SQLAlchemy로 중복 선언하면 손작성 마이그레이션과의 2번째
진실원이 하나 더 늘 뿐이라(§4-2 R1 드리프트 부담) 컬럼 타입/nullable/
server_default만 미러링한다(O1~O3과 동일 원칙).

## `relationship()` 없음
§6 3조건(AND) 판정 결과 device graph는 (c) write/identity-map 미충족이라
전량 raw 유지 확정(§6 "확정 잔존" 표) — 이 파일 어떤 엔티티도 `relationship()`을
선언하지 않는다.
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


class Aircon(Base):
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


class Hub(Base):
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


class Node(Base):
    """`nodes` 테이블 — 허브에 붙는 센서/IR 노드."""

    __tablename__ = "nodes"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    # aircon_id: 노드가 허브에 먼저 붙고 에어컨 페어링은 나중(20260608_0001) — nullable.
    aircon_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("aircons.id"), default=None
    )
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
