"""`store_invitations` declarative 모델 — 매장 연결키(초대코드) 해시."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.adapters.outbound.persistence.orm.base import Base


class StoreInvitationRow(Base):
    """`store_invitations` 테이블 — 매장 연결키(초대코드) 해시 저장."""

    __tablename__ = "store_invitations"
    __table_args__ = (
        UniqueConstraint("code_hash", name="uq_store_invitations_code_hash"),
        Index(
            "uq_store_invitations_open_per_store_role",
            "store_id",
            "invite_role",
            unique=True,
            postgresql_where=text("used_at is null and revoked_at is null"),
        ),
        CheckConstraint(
            "invite_role IN ('owner', 'manager', 'staff', 'viewer')",
            name="ck_store_invitations_invite_role",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    code_hash: Mapped[str] = mapped_column(Text)
    invite_role: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    created_by_member_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("members.id"), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
