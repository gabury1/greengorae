"""`members`/`memberships` declarative 모델.

- FK: `MembershipRow.member_id → members.id`, `MembershipRow.store_id → stores.id`.
  store_id FK는 orm/store.py가 StoreRow를 같은 Base.metadata에 매핑한 뒤에야 붙는다 —
  미매핑 테이블을 문자열로 가리키는 FK는 sorted_tables 정렬에서 NoReferencedTableError로 죽기 때문.
- DB CHECK/UNIQUE/부분 UNIQUE 제약을 `__table_args__`에 미러링한다(D25 — ORM이 스키마
  진실원). `uq_memberships_active_owner_per_store`는 20260709_0002가 DROP했으므로
  여기 없다 — 있으면 실제 DB와 어긋난다.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.adapters.outbound.persistence.orm.base import Base


class MemberRow(Base):
    """`members` 테이블 — 대시보드 사용자(플랫폼 admin 겸용)."""

    __tablename__ = "members"
    __table_args__ = (
        UniqueConstraint("oauth_provider", "oauth_subject", name="uq_members_oauth_identity"),
        CheckConstraint(
            "oauth_provider IN ('kakao', 'naver', 'google', 'apple')",
            name="ck_members_oauth_provider",
        ),
        CheckConstraint("status IN ('active', 'suspended')", name="ck_members_status"),
    )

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
    __table_args__ = (
        # 같은 (회원, 매장) 쌍의 중복 행만 막는다. 한 회원이 **여러 매장**에 동시에 active
        # 인 것은 허용된다(다점포 점주·겸직) — 이를 막던 부분 UNIQUE
        # `uq_memberships_active_member_one_store`는 20260728_0001에서 철거했다.
        UniqueConstraint("member_id", "store_id", name="uq_memberships_member_id_store_id"),
        CheckConstraint(
            "store_role IN ('owner', 'manager', 'staff', 'viewer')",
            name="ck_memberships_store_role",
        ),
        CheckConstraint("status IN ('active', 'archived')", name="ck_memberships_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    member_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("members.id"))
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    store_role: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'active'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
