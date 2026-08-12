"""`store_invitations` declarative 모델 — 매장 연결키(초대코드) 해시.

- member 소유 테이블 — `store_invitations` 쓰기의 프로덕션 소비자는 postgres_member_repository.py다.
  (auth 저장소는 이 테이블을 만지지 않는다.)
- FK: `StoreInvitationRow.created_by_member_id → members.id`는 orm/member.py가 members를,
  `StoreInvitationRow.store_id → stores.id`는 orm/store.py가 StoreRow를 매핑한 뒤에야 붙는다 —
  세 파일이 orm/base.py의 공통 `Base` 하나를 공유하므로 크로스파일 FK가 해소된다. 문자열
  FK 대상은 지연 해석이라 import 순서는 무관하지만, sorted_tables 정렬 시점엔 대상 테이블이
  같은 Base.metadata에 등록돼 있어야 NoReferencedTableError를 피한다 — 배럴(orm/__init__.py)이
  전 엔티티 전량 등록을 보장한다.
- DB CHECK/UNIQUE/부분 UNIQUE 제약을 `__table_args__`에 미러링한다(D25 — ORM이
  스키마 진실원).
"""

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
