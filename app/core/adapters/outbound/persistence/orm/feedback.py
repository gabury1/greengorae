"""`comfort_feedback` declarative 모델.

- FK: `store_id → stores.id`는 `orm/store.py`가 매핑한다 — 크로스파일이지만 같은
  `Base.metadata` 공유로 해소된다. `zone_id → zones.id`(`orm/zone.py`)도 같은 모양이다.
- JSONB 컬럼 없음. (다른 orm 모듈의 "`MutableDict` 안 씀" 규약은 여기선 해당 사항 없다.)
- DB CHECK 제약·인덱스를 `__table_args__`에 미러링한다(D25 — ORM이 스키마 진실원).
- `relationship()` 없음.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.adapters.outbound.persistence.orm.base import Base


class ComfortFeedbackRow(Base):
    """`comfort_feedback` 테이블 — 손님 쾌적도 피드백(추워요/더워요/일시정지)."""

    __tablename__ = "comfort_feedback"
    __table_args__ = (
        Index("ix_comfort_feedback_store_created_at", "store_id", text("created_at desc")),
        # "이 존에 최근 뭐가 왔나" 가 제어의 입력이다(20260814_0002). 위 매장 축 인덱스와
        # 같은 `created_at desc` 인 것은 같은 이유다 — 읽는 질의가 전부 최근 것부터다.
        Index("ix_comfort_feedback_zone_created", "zone_id", text("created_at desc")),
        CheckConstraint(
            "feedback_type IN ('TOO_HOT', 'TOO_COLD', 'PAUSE_AUTOMATION')",
            name="ck_comfort_feedback_feedback_type",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    member_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("members.id"))
    # zone_id: 존을 못 정한 반응도 원장에 남는다 — nullable(20260814_0002). 옛 행에는
    # 값이 없고, 앱이 존을 안 보내는 동안 들어오는 행도 NULL 이다. 매장 귀속은 위
    # `store_id` 가 지므로 이 칸이 비어도 행이 미아가 되지 않는다.
    zone_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("zones.id"), default=None)
    feedback_type: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
