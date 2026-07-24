"""`work_orders`/`work_order_devices` declarative 모델 — 설치 작업서(ops).

- FK: `WorkOrderDeviceRow.work_order_id → work_orders.id`(ON DELETE CASCADE)는 WorkOrderRow가
  이 파일 안에서 함께 매핑돼 같은 Base.metadata에서 즉시 해소된다. `WorkOrderRow.store_id →
  stores.id`(orm/store.py), `WorkOrderDeviceRow.hub_id → hubs.id`·`node_id → nodes.id`
  (둘 다 SET NULL, orm/device.py)는 대상 테이블이 같은 Base.metadata에 매핑된 뒤에야
  붙는다 — 미매핑 테이블을 문자열로 가리키는 FK는 sorted_tables 정렬에서
  NoReferencedTableError로 죽기 때문. 배럴(orm/__init__.py)이 전 엔티티 전량 등록을 보장한다.
- ondelete는 마이그레이션(20260706_0001)과 lockstep: work_order_id=CASCADE,
  hub_id/node_id=SET NULL, store_id=기본(NO ACTION).
- DB CHECK/부분 UNIQUE 제약은 ORM에 미러링하지 않는다(DB가 강제 — 중복 선언은 2번째
  진실원). 컬럼 타입/nullable/server_default만 맞춘다.
- `relationship()` 없음 — work_order read는 명시 join 유지.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Optional

from sqlalchemy import Date, DateTime, ForeignKey, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.adapters.outbound.persistence.orm.base import Base


class WorkOrderRow(Base):
    """`work_orders` 테이블 — 설치 작업서."""

    __tablename__ = "work_orders"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    installer_name: Mapped[str] = mapped_column(Text)
    installer_phone: Mapped[Optional[str]] = mapped_column(Text, default=None)
    scheduled_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(Text, server_default=text("'SCHEDULED'"))
    note: Mapped[Optional[str]] = mapped_column(Text, default=None)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    canceled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WorkOrderDeviceRow(Base):
    """`work_order_devices` 테이블 — 작업서에 등록된 장치 스냅샷(허브/노드)."""

    __tablename__ = "work_order_devices"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    work_order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("work_orders.id", ondelete="CASCADE"))
    device_kind: Mapped[str] = mapped_column(Text)
    hub_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("hubs.id", ondelete="SET NULL"), default=None
    )
    node_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("nodes.id", ondelete="SET NULL"), default=None
    )
    mac_address: Mapped[str] = mapped_column(Text)
    name: Mapped[Optional[str]] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
