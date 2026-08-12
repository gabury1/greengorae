"""`members`/`memberships` declarative 모델.

- FK: `MembershipRow.member_id → members.id`, `MembershipRow.store_id → stores.id`.
  store_id FK는 orm/store.py가 StoreRow를 같은 Base.metadata에 매핑한 뒤에야 붙는다 —
  미매핑 테이블을 문자열로 가리키는 FK는 sorted_tables 정렬에서 NoReferencedTableError로 죽기 때문.
- DB CHECK/UNIQUE/부분 UNIQUE 제약을 `__table_args__`에 미러링한다(D25 — ORM이 스키마
  진실원). `uq_memberships_active_owner_per_store`는 20260709_0002가 DROP했으므로
  여기 없다 — 있으면 실제 DB와 어긋난다.
- `members.status` CHECK는 문자열을 베끼지 않고 **도메인 enum(`MemberStatus`)에서 만든다.**
  값이 하나 늘 때 도메인·스키마 두 곳을 따로 고치면 한쪽만 바뀌는 사고가 난다 — 실제로
  "한 회원 = 활성 매장 1곳" 규칙이 그렇게 11곳까지 번졌다(20260728_0001). 어댑터가 도메인을
  참조하는 방향이라 헥사고날 레이어 계약(`adapters → domain.models`)에 어긋나지 않는다.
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
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.domain.models.member.member import MemberStatus, OauthProvider

from app.core.adapters.outbound.persistence.orm.base import Base


def _sql_values(enum_type) -> str:
    """도메인 enum의 값 목록을 CHECK 제약에 넣을 SQL 리터럴로 만든다.

    값 목록을 손으로 베끼면 도메인과 스키마가 갈린다 — enum에 값이 하나 늘 때 한쪽만
    고치는 사고가 나기 때문이다. 여기서 만들면 도메인이 곧 정의고, 스키마는 그걸 따른다
    (실제 DB 반영은 마이그레이션이 별도로 진다).
    """
    return ", ".join(f"'{member.value}'" for member in enum_type)


class MemberRow(Base):
    """`members` 테이블 — 대시보드 사용자(플랫폼 admin 겸용)."""

    __tablename__ = "members"
    __table_args__ = (
        UniqueConstraint("oauth_provider", "oauth_subject", name="uq_members_oauth_identity"),
        CheckConstraint(
            f"oauth_provider IN ({_sql_values(OauthProvider)})",
            name="ck_members_oauth_provider",
        ),
        CheckConstraint(f"status IN ({_sql_values(MemberStatus)})", name="ck_members_status"),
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
