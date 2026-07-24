"""`members`/`memberships` declarative 모델.

- FK: `MembershipRow.member_id → members.id`, `MembershipRow.store_id → stores.id`.
  store_id FK는 orm/store.py가 StoreRow를 같은 Base.metadata에 매핑한 뒤에야 붙는다 —
  미매핑 테이블을 문자열로 가리키는 FK는 sorted_tables 정렬에서 NoReferencedTableError로 죽기 때문.
- DB CHECK/부분 UNIQUE 제약은 ORM에 미러링하지 않는다(DB가 강제 — 중복 선언은 2번째 진실원).
  컬럼 타입/nullable/server_default만 맞춘다.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Optional

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.adapters.outbound.persistence.orm.base import Base


class MemberRow(Base):
    """`members` 테이블 — 대시보드 사용자(플랫폼 admin 겸용)."""

    __tablename__ = "members"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    email: Mapped[Optional[str]] = mapped_column(Text, default=None)
    name: Mapped[str] = mapped_column(Text)
    phone: Mapped[Optional[str]] = mapped_column(Text, default=None)
    birthdate: Mapped[Optional[date]] = mapped_column(Date, default=None)
    gender: Mapped[Optional[str]] = mapped_column(Text, default=None)
    region: Mapped[Optional[str]] = mapped_column(Text, default=None)
    oauth_provider: Mapped[str] = mapped_column(Text)
    oauth_subject: Mapped[str] = mapped_column(Text)
    is_platform_admin: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    status: Mapped[str] = mapped_column(Text, server_default=text("'active'"))
    withdrawn_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    terms_agreed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    privacy_agreed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    marketing_opt_in: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MembershipRow(Base):
    """`memberships` 테이블 — member↔store 소속(role/status)."""

    __tablename__ = "memberships"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    member_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("members.id"))
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    store_role: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'active'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
