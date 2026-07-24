"""`refresh_tokens` declarative 모델.

- `members`는 orm/member.py가 이미 매핑 — 여기서 재선언하면 `InvalidRequestError`
  (Table already defined). auth 저장소가 `MembershipRow`이 필요할 땐 orm/member.py의
  클래스를 import 재사용한다.
- FK: `RefreshTokenRow.member_id → members.id` 유지(members는 orm/member.py가 먼저 매핑) —
  두 파일이 orm/base.py의 공통 `Base` 하나를 공유하므로 크로스파일 FK가 해소된다.
- DB CHECK/부분 UNIQUE 제약은 ORM에 미러링하지 않는다(DB가 강제 — 중복 선언은 2번째
  진실원). 컬럼 타입/nullable/server_default만 맞춘다.
- `store_invitations`(`StoreInvitationRow`)는 member 소유라 orm/invitation.py로 옮겼다.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.adapters.outbound.persistence.orm.base import Base


class RefreshTokenRow(Base):
    """`refresh_tokens` 테이블 — member당 활성 토큰 1개(부분 UNIQUE는 DB가 강제)."""

    __tablename__ = "refresh_tokens"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    member_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("members.id"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
