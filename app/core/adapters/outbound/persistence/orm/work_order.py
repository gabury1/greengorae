"""adapters/outbound · Row — `work_orders`/`work_order_devices` 두 테이블의 거울.

설치 작업서 한 행과 그 작업서에 배정된 장치 스냅샷 한 행을 코드로 든다. 컬럼·인덱스·제약을
스키마와 1:1로 지고, 그 밖의 것은 아무것도 지지 않는다 — 상태 전이나 값 규칙은 도메인
(`WorkOrder`)이, 조회 조립은 저장소 어댑터가 진다.

- 도메인 `WorkOrder` 와 두 벌인 것이 정상이다. 저쪽은 업무가 바뀔 때, 이쪽은 스키마가
  바뀔 때 바뀐다 — 예컨대 `status` 가 저쪽에서는 `WorkOrderStatus` 고 여기서는 `Text` 다.
- 포트 밖으로 나가지 않는다. 이 타입을 다루는 것은 `persistence/` 안의 어댑터뿐이고,
  경계로는 엔티티나 View 로 옮겨 담아 내보낸다.
- FK: `WorkOrderDeviceRow.work_order_id → work_orders.id`(ON DELETE CASCADE)는 WorkOrderRow가
  이 파일 안에서 함께 매핑돼 같은 Base.metadata에서 즉시 해소된다. `WorkOrderRow.store_id →
  stores.id`(orm/store.py), `WorkOrderDeviceRow.hub_id → hubs.id`·`node_id → nodes.id`
  (둘 다 SET NULL, orm/device.py)는 대상 테이블이 같은 Base.metadata에 매핑된 뒤에야
  붙는다 — 미매핑 테이블을 문자열로 가리키는 FK는 sorted_tables 정렬에서
  NoReferencedTableError로 죽기 때문. 배럴(orm/__init__.py)이 전 엔티티 전량 등록을 보장한다.
- ondelete는 마이그레이션(20260706_0001)과 lockstep: work_order_id=CASCADE,
  hub_id/node_id=SET NULL, store_id=기본(NO ACTION).
- DB CHECK/부분 UNIQUE 제약·인덱스를 `__table_args__`에 미러링한다(D25 — ORM이 스키마
  진실원).
- `relationship()` 없음 — work_order read는 명시 join 유지.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Optional

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.adapters.outbound.persistence.orm.base import Base


class WorkOrderRow(Base):
    """`work_orders` 테이블 — 설치 작업서."""

    __tablename__ = "work_orders"
    __table_args__ = (
        Index("ix_work_orders_store_id", "store_id"),
        Index("ix_work_orders_status_scheduled_date", "status", "scheduled_date"),
        CheckConstraint("status IN ('SCHEDULED', 'COMPLETED', 'CANCELED')", name="ck_work_orders_status"),
        CheckConstraint(
            "btrim(installer_name) <> '' AND char_length(installer_name) <= 100",
            name="ck_work_orders_installer_name",
        ),
        CheckConstraint(
            "installer_phone IS NULL OR char_length(installer_phone) <= 32",
            name="ck_work_orders_installer_phone_len",
        ),
        CheckConstraint("note IS NULL OR char_length(note) <= 500", name="ck_work_orders_note_len"),
    )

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
    __table_args__ = (
        # DB의 이 FK 이름만 "fk_<table>_<column>_<referred_table>" 일반 규약을 안 따르고
        # "_work_orders" 접미사가 빠져 있다(실측) — naming_convention이 못 잡으므로 명시.
        ForeignKeyConstraint(
            ["work_order_id"],
            ["work_orders.id"],
            name="fk_work_order_devices_work_order_id",
            ondelete="CASCADE",
        ),
        Index("ix_work_order_devices_work_order_id", "work_order_id"),
        Index("ix_work_order_devices_hub_id", "hub_id", postgresql_where=text("hub_id IS NOT NULL")),
        Index(
            "ix_work_order_devices_node_id",
            "node_id",
            postgresql_where=text("node_id IS NOT NULL"),
        ),
        Index(
            "uq_work_order_devices_hub",
            "work_order_id",
            "hub_id",
            unique=True,
            postgresql_where=text("hub_id IS NOT NULL"),
        ),
        Index(
            "uq_work_order_devices_node",
            "work_order_id",
            "node_id",
            unique=True,
            postgresql_where=text("node_id IS NOT NULL"),
        ),
        CheckConstraint("device_kind IN ('HUB', 'NODE')", name="ck_work_order_devices_kind"),
        CheckConstraint(
            "(device_kind = 'HUB' AND node_id IS NULL) OR (device_kind = 'NODE' AND hub_id IS NULL)",
            name="ck_work_order_devices_kind_ref",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    work_order_id: Mapped[uuid.UUID] = mapped_column()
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
