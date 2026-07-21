"""`refresh_tokens`/`store_invitations` declarative 모델.

- `members`/`memberships`는 orm/member.py가 이미 매핑 — 여기서 재선언하면
  `InvalidRequestError`(Table already defined). auth 저장소가 `Membership`이 필요할 땐
  orm/member.py의 클래스를 import 재사용한다.
- FK: `RefreshToken.member_id`/`StoreInvitation.created_by_member_id → members.id` 유지
  (members는 orm/member.py가 먼저 매핑). `StoreInvitation.store_id → stores.id` FK는
  orm/store.py가 Store를 같은 Base.metadata에 매핑한 뒤에야 붙는다 — 미매핑 테이블을
  문자열로 가리키는 FK는 sorted_tables 정렬에서 NoReferencedTableError로 죽기 때문.
- DB CHECK/부분 UNIQUE 제약은 ORM에 미러링하지 않는다(DB가 강제 — 중복 선언은 2번째
  진실원). 컬럼 타입/nullable/server_default만 맞춘다.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.adapters.outbound.persistence.orm.base import Base


class RefreshToken(Base):
    """`refresh_tokens` 테이블 — member당 활성 토큰 1개(부분 UNIQUE는 DB가 강제)."""

    __tablename__ = "refresh_tokens"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    member_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("members.id"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class StoreInvitation(Base):
    """`store_invitations` 테이블 — 매장 연결키(초대코드) 해시 저장."""

    __tablename__ = "store_invitations"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    code_hash: Mapped[str] = mapped_column(Text)
    invite_role: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    created_by_member_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("members.id"), default=None
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
