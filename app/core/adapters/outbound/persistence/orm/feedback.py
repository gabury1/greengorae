"""`comfort_feedback` declarative 모델.

- FK: `store_id → stores.id`는 `orm/store.py`가 매핑한다 — 크로스파일이지만 같은
  `Base.metadata` 공유로 해소된다.
- JSONB 컬럼 없음. (다른 orm 모듈의 "`MutableDict` 안 씀" 규약은 여기선 해당 사항 없다.)
- DB CHECK 제약·인덱스를 `__table_args__`에 미러링한다(D25 — ORM이 스키마 진실원).
- `relationship()` 없음.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.adapters.outbound.persistence.orm.base import Base


class ComfortFeedbackRow(Base):
    """`comfort_feedback` 테이블 — 손님 쾌적도 피드백(추워요/더워요/일시정지)."""

    __tablename__ = "comfort_feedback"
    __table_args__ = (
        Index("ix_comfort_feedback_store_created_at", "store_id", text("created_at desc")),
        CheckConstraint(
            "feedback_type IN ('TOO_HOT', 'TOO_COLD', 'PAUSE_AUTOMATION')",
            name="ck_comfort_feedback_feedback_type",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    member_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("members.id"))
    feedback_type: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
